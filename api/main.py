"""The API and the case manager screens (FastAPI).

    uvicorn api.main:app --port 8000                 # needs the MCP server running (MCP_SERVER_URL)
    UCJ_START_MCP=1 uvicorn api.main:app --port 8000 # starts its own MCP server on the same database

Rules:
  * Receiving a message saves it and starts the graph in the background (it takes tens of seconds);
    the screens read the status from the database.
  * Decisions resume the paused graph. Its apply step makes no model calls, so it runs inline and
    the response has the final status. The API itself never posts to the journal or writes to
    `claimants`: only the graph's apply step does, after a person's decision.
  * One decision per message: a second one gets 409.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from agents.schemas import Decision
from api import queries
from api.identity import CASE_MANAGERS, COOKIE, case_manager, chosen
from api.models import (DecisionResult, EditRequest, MessageAccepted, MessageDetail, NewMessage, QueueRow,
                        RejectRequest)
from config.settings import PROJECT_ROOT, settings
from data.db import connect
from orchestrator import store
from orchestrator.nodes import Deps
from orchestrator.runner import NotPaused, Runner
from ui.templates import STATIC_DIR, STATUS_FILTER_LABELS, form_errors, make_templates

log = logging.getLogger("ucj.api")
RESULTS_DIR = PROJECT_ROOT / "eval" / "results"


def create_app(runner: Runner | None = None, db_path: str | Path | None = None,
               results_dir: str | Path | None = None, start_mcp: bool | None = None) -> FastAPI:
    """runner: tests pass one with scripted models. start_mcp: start an MCP server on db_path
    (default: env UCJ_START_MCP=1)."""
    db_path = Path(db_path or (runner.deps.db_path if runner else settings.db_path))
    results_dir = Path(results_dir or RESULTS_DIR)
    if start_mcp is None:
        start_mcp = os.getenv("UCJ_START_MCP") == "1"
    templates = make_templates()
    # Behind a proxy that serves the app under a prefix and strips it before forwarding (the lab's
    # https://<host>/proxy/8000/), every address the app writes needs the prefix: UCJ_ROOT_PATH.
    root = os.getenv("UCJ_ROOT_PATH", "").rstrip("/")
    templates.env.globals["root"] = root

    # Redirects (Location headers) are NOT prefixed: the lab proxy rewrites them and adds the
    # prefix itself (prefixing here gave /proxy/8000/proxy/8000/). UCJ_PREFIX_REDIRECTS=1 is for a
    # proxy that doesn't rewrite them.
    redirect_root = root if os.getenv("UCJ_PREFIX_REDIRECTS") == "1" else ""

    def go(path: str) -> RedirectResponse:
        """303 to an app path."""
        return RedirectResponse(redirect_root + path, status_code=303)
    running: set[int] = set()        # messages whose graph is running in this process

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        server = None
        if app.state.runner is None:
            mcp_url = settings.mcp_url
            if start_mcp:
                from mcp_server.launch import ServerProcess

                server = ServerProcess(db_path, db_path.with_suffix(".mcp.log"))
                mcp_url = server.start()
            app.state.runner = Runner(deps=Deps.from_settings(db_path=db_path, mcp_url=mcp_url))
        # The graph is compiled once and the checkpointer stays open while the app runs; the agents
        # are built once, on first use, and shared by every message (BUILD-ONCE-PLAN.md).
        await app.state.runner.open()
        try:
            yield
        finally:
            await app.state.runner.close()
            if server:
                server.stop()

    app = FastAPI(title="UC journal assistant", lifespan=lifespan)
    app.state.runner = runner
    app.mount("/ui/static", StaticFiles(directory=STATIC_DIR), name="static")

    # The pages load their stylesheet, script and icon from addresses without a file extension:
    # the lab's proxy answers requests ending in .css, .js or .svg itself (404), so it never
    # forwards them to the app. Same files as /ui/static/.
    assets = {"app-css": ("app.css", "text/css"),
              "govuk-frontend-js": ("govuk/govuk-frontend.min.js", "text/javascript"),
              "favicon": ("icons/favicon.svg", "image/svg+xml")}

    @app.get("/ui/assets/{name}", include_in_schema=False)
    async def asset(name: str) -> Response:
        if name not in assets:
            raise HTTPException(404, "not found")
        file, media = assets[name]
        return FileResponse(STATIC_DIR / file, media_type=media, headers={"Cache-Control": "public, max-age=300"})

    async def conn():
        """Async, so it opens on the event loop's thread, where the async routes use it."""
        c = connect(db_path)
        try:
            yield c
        finally:
            c.close()

    def get_runner(request: Request) -> Runner:
        return request.app.state.runner

    async def run_in_background(r: Runner, message_id: int) -> None:
        """Runs the graph to the approval pause or the end. Any error the graph doesn't handle
        itself marks the message failed, so it never sits in "processing" for ever."""
        running.add(message_id)
        try:
            await r.run_message(message_id)
        except Exception as e:  # noqa: BLE001
            log.exception("graph run failed for message %s", message_id)
            c = connect(db_path)
            try:
                store.set_status(c, message_id, "failed", f"internal: {type(e).__name__}")
                store.record(c, "orchestrator", "failed", message_id, store.get_message(c, message_id)["claimant_id"],
                             allowed=False, reason=f"internal: {type(e).__name__}")
            finally:
                c.close()
        finally:
            running.discard(message_id)

    async def decide(r: Runner, c, message_id: int, decision: Decision) -> DecisionResult:
        """The one decision path for the JSON endpoints and the form. 404 unknown, 409 not paused."""
        msg = store.get_message(c, message_id)
        if msg is None or msg["direction"] != "in":
            raise HTTPException(404, "message not found")
        if message_id in running:
            raise HTTPException(409, "the graph is still running for this message")
        try:
            status = await r.resume(message_id, decision)
        except NotPaused as e:
            raise HTTPException(409, str(e)) from e
        return DecisionResult(message_id=message_id, status=status)

    # ── JSON API ──────────────────────────────────────────────────────────────
    @app.post("/messages", status_code=202)
    async def receive_message(req: NewMessage, bg: BackgroundTasks, c=Depends(conn),
                              r: Runner = Depends(get_runner)) -> MessageAccepted:
        try:   # synthetic claimants only: every claimant in this database is made up
            message_id = store.insert_message(c, req.claimant_id, req.body)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        bg.add_task(run_in_background, r, message_id)
        return MessageAccepted(message_id=message_id, status="received")

    @app.get("/queue")
    async def queue(status: str | None = None, vulnerable_only: bool = False, c=Depends(conn)) -> list[QueueRow]:
        if status and status not in queries.STATUS_FILTERS:
            raise HTTPException(422, f"status must be one of {', '.join(queries.STATUS_FILTERS)}")
        return queries.queue_rows(c, status, vulnerable_only)

    @app.get("/messages/{message_id}")
    async def message_detail(message_id: int, c=Depends(conn)) -> MessageDetail:
        detail = queries.message_detail(c, message_id)
        if detail is None:
            raise HTTPException(404, "message not found")
        return detail

    @app.get("/messages/{message_id}/audit")
    async def audit_story(message_id: int, c=Depends(conn)) -> list[dict]:
        if store.get_message(c, message_id) is None:
            raise HTTPException(404, "message not found")
        return queries.audit_story(c, message_id)

    @app.post("/messages/{message_id}/approve")
    async def approve(message_id: int, who: str = Depends(case_manager), c=Depends(conn),
                      r: Runner = Depends(get_runner)) -> DecisionResult:
        return await decide(r, c, message_id, Decision(action="approve", decided_by=who))

    @app.post("/messages/{message_id}/edit")
    async def edit(message_id: int, req: EditRequest, who: str = Depends(case_manager), c=Depends(conn),
                   r: Runner = Depends(get_runner)) -> DecisionResult:
        return await decide(r, c, message_id, Decision(action="edit", edited_body=req.edited_body, decided_by=who))

    @app.post("/messages/{message_id}/reject")
    async def reject(message_id: int, req: RejectRequest | None = None, who: str = Depends(case_manager),
                     c=Depends(conn), r: Runner = Depends(get_runner)) -> DecisionResult:
        reason = req.reason if req else None
        return await decide(r, c, message_id, Decision(action="reject", reason=reason or None, decided_by=who))

    @app.get("/metrics")
    async def metrics(c=Depends(conn)) -> dict:
        return {"latest": queries.latest_results(results_dir), "cost": queries.cost_of_latest(results_dir),
                "this_database": queries.run_summary(c)}

    # ── HTML pages ────────────────────────────────────────────────────────────
    def page(request: Request, name: str, status_code: int = 200, **ctx) -> HTMLResponse:
        ctx.setdefault("errors", [])
        return templates.TemplateResponse(request, name, {"case_manager": chosen(request), **ctx},
                                          status_code=status_code)

    def need_who(request: Request) -> RedirectResponse | None:
        if chosen(request) is None:
            nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            return go(f"/ui/who?next={nxt}")
        return None

    @app.get("/", response_class=HTMLResponse)
    async def queue_page(request: Request, status: str | None = None, vulnerable_only: bool = False,
                         done: int | None = None, outcome: str | None = None, c=Depends(conn)):
        if (redirect := need_who(request)) is not None:
            return redirect
        status = status if status in queries.STATUS_FILTERS else "to_review"
        banner = None
        if done is not None:
            banner = (f"Message {done} returned for a manual reply" if outcome == "manual_reply"
                      else f"Reply posted for message {done}")
        return page(request, "queue.html", nav="queue", rows=queries.queue_rows(c, status, vulnerable_only),
                    vulnerable_only=vulnerable_only, done=banner,
                    status_items=[{"value": k, "text": v, "selected": k == status}
                                  for k, v in STATUS_FILTER_LABELS.items()],
                    empty_text="There are no messages to review." if status == "to_review"
                    else "There are no messages with this status.")

    def message_page_response(request: Request, c, message_id: int, status_code: int = 200, errors=None,
                              field_errors=None, form=None) -> HTMLResponse:
        detail = queries.message_detail(c, message_id)
        if detail is None:
            raise HTTPException(404, "message not found")
        return page(request, "message.html", status_code=status_code, nav="queue", m=detail,
                    errors=errors or [], field_errors=field_errors or {},
                    form=form or {"action": None, "edited_body": None, "reason": None})

    @app.get("/ui/messages/{message_id}", response_class=HTMLResponse)
    async def message_page(request: Request, message_id: int, c=Depends(conn)):
        if (redirect := need_who(request)) is not None:
            return redirect
        return message_page_response(request, c, message_id)

    @app.post("/ui/messages/{message_id}/decision", response_class=HTMLResponse)
    async def decision_form(request: Request, message_id: int, action: str | None = Form(None),
                            edited_body: str | None = Form(None), reason: str | None = Form(None),
                            c=Depends(conn), r: Runner = Depends(get_runner)) -> Response:
        """Valid: 303 to the message page. Invalid: the message page again, status 400, with errors."""
        who = chosen(request)
        if who is None:
            return go(f"/ui/who?next=/ui/messages/{message_id}")
        form = {"action": action, "edited_body": edited_body, "reason": reason}
        errors = form_errors(action, edited_body)
        if errors:
            field = errors[0]["href"].lstrip("#")
            return message_page_response(request, c, message_id, 400, errors, {field: errors[0]["text"]}, form)
        decision = Decision(action=action, decided_by=who,
                            edited_body=edited_body if action == "edit" else None,
                            reason=(reason or "").strip() or None if action == "reject" else None)
        try:
            await decide(r, c, message_id, decision)
        except HTTPException as e:
            if e.status_code != 409:
                raise
            return message_page_response(request, c, message_id, 409,
                                         [{"text": "This message has already been decided", "href": "#main-content"}])
        return go(f"/ui/messages/{message_id}")

    @app.get("/ui/who", response_class=HTMLResponse)
    async def choose_case_manager(request: Request, next: str = "/"):
        current = chosen(request)
        return page(request, "who.html", next_url=_safe_next(next),
                    items=[{"value": n, "text": n, "checked": n == current} for n in CASE_MANAGERS])

    @app.post("/ui/who", response_class=HTMLResponse)
    async def set_case_manager(request: Request, name: str | None = Form(None), next: str = Form("/")):
        if name not in CASE_MANAGERS:
            return page(request, "who.html", 400, next_url=_safe_next(next),
                        errors=[{"text": "Select your name", "href": "#name"}],
                        items=[{"value": n, "text": n} for n in CASE_MANAGERS])
        resp = go(_safe_next(next))
        resp.set_cookie(COOKIE, name, httponly=True, samesite="lax", max_age=60 * 60 * 12)
        return resp

    @app.get("/ui/metrics", response_class=HTMLResponse)
    async def metrics_page(request: Request, c=Depends(conn)):
        return page(request, "metrics.html", nav="metrics", results=queries.latest_results(results_dir),
                    cost=queries.cost_of_latest(results_dir), summary=queries.run_summary(c))

    # ── errors: HTML pages for the screens, JSON for the API ──────────────────
    def wants_html(request: Request) -> bool:
        return request.url.path == "/" or request.url.path.startswith("/ui/")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if wants_html(request) and exc.status_code == 404:
            return page(request, "404.html", 404)
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(ValidationError)
    async def decision_invalid(request: Request, exc: ValidationError):
        return JSONResponse({"detail": exc.errors(include_url=False, include_context=False)}, status_code=422)

    @app.exception_handler(Exception)
    async def server_error(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        if wants_html(request):
            return page(request, "500.html", 500)
        return JSONResponse({"detail": "internal error"}, status_code=500)

    return app


def _safe_next(url: str | None) -> str:
    """Only paths on this site, never another host."""
    return url if url and url.startswith("/") and not url.startswith("//") else "/"


app = create_app()
