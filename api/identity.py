"""Who the case manager is. No real login this week (out of scope, see docs/iso-note): a choice of
synthetic name, kept in a cookie, is enough for the audit log to record who decided."""

from __future__ import annotations

from fastapi import HTTPException, Request

CASE_MANAGERS: list[str] = ["Sam Ridley", "Priya Nair", "Tom Okafor"]   # synthetic names for the demo
COOKIE = "ucj_case_manager"
HEADER = "X-Case-Manager"            # for JSON clients and scripts (data/demo.py, curl)


def chosen(request: Request) -> str | None:
    """The chosen name, or None. Only names on the list count."""
    for name in (request.cookies.get(COOKIE), request.headers.get(HEADER)):
        if name in CASE_MANAGERS:
            return name
    return None


def case_manager(request: Request) -> str:
    """Reads the chosen name from the cookie (or header). 401 if none chosen."""
    name = chosen(request)
    if name is None:
        raise HTTPException(401, "Choose a case manager first: /ui/who, or send the X-Case-Manager header.")
    return name
