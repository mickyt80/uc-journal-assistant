"""Spike Q1 (effort), Q2 (structured output), Q5 (refusals and fallbacks), Q6 (token counts).

Part A (offline, no API key): builds each request and prints what would be sent to the API.
Part B (online, needs ANTHROPIC_API_KEY in .env): makes real calls to claude-opus-5-5.

Run:  python spike/spike_model.py            (part A, then part B if a key is set)
      python spike/spike_model.py --offline  (part A only)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from typing import Literal

from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy, ToolStrategy
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field

from config.settings import settings

MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class Triage(BaseModel):
    """Issues found in a journal message."""

    issue_types: list[Literal["payment_query", "change_of_rent", "health", "other"]]
    vulnerable: bool = Field(description="True if the message suggests the claimant may be at risk")


MESSAGE = "Why is my payment £80 lower this month? My rent also went up to £750 from 1 May."


def make_llm(api_key: str, **extra) -> ChatAnthropic:
    return ChatAnthropic(model=MODEL, api_key=api_key, max_tokens=4000, **extra)


def show(title: str, value) -> None:
    print(f"  {title}: {value}")


# ---------------------------------------------------------------- Part A: offline
def part_a() -> None:
    print("\n=== Part A: request payloads (offline) ===")
    msgs = [HumanMessage("hi")]

    print("\nQ1 effort")
    llm = make_llm("offline", effort="low")
    show("effort='low' at construction -> output_config", llm._get_request_payload(msgs).get("output_config"))
    show("effort='high' at call time  -> output_config", llm._get_request_payload(msgs, effort="high").get("output_config"))
    show("thinking added by ChatAnthropic (adaptive is OK on Opus 5.5)", llm._get_request_payload(msgs).get("thinking"))

    print("\nQ2 structured output")
    p = make_llm("offline")._get_request_payload(msgs, response_format={"type": "json_schema", "json_schema": {"name": "Triage", "schema": Triage.model_json_schema()}})
    show("native response_format -> output_config.format.type", p.get("output_config", {}).get("format", {}).get("type"))
    show("native response_format -> tool_choice (should be absent)", p.get("tool_choice"))
    show("ToolStrategy in create_agent forces", "tool_choice='any' (langchain/agents/factory.py) -> expect 400 on Opus 5.5")

    print("\nQ5 fallbacks")
    llm = make_llm("offline", betas=[FALLBACK_BETA], model_kwargs={"fallbacks": "default"})
    p = llm._get_request_payload(msgs)
    show("fallbacks in payload", p.get("fallbacks"))
    show("betas in payload (routes to client.beta.messages)", p.get("betas"))


# ---------------------------------------------------------------- Part B: online
def part_b(api_key: str) -> None:
    print("\n=== Part B: live calls to", MODEL, "===")

    print("\nQ1 effort + Q6 usage")
    for effort in ("low", "medium", "high"):
        try:
            msg = make_llm(api_key, effort=effort).invoke("In one sentence: what is Universal Credit?")
            u = msg.usage_metadata or {}
            show(f"effort={effort}", f"OK  input={u.get('input_tokens')} output={u.get('output_tokens')} "
                 f"stop_reason={msg.response_metadata.get('stop_reason')}")
        except Exception as e:  # noqa: BLE001
            show(f"effort={effort}", f"FAILED {type(e).__name__}: {str(e)[:200]}")

    print("\nQ2 structured output through create_agent")
    for name, fmt in (("ProviderStrategy", ProviderStrategy(Triage)), ("ToolStrategy", ToolStrategy(Triage)),
                      ("plain schema (auto)", Triage)):
        try:
            agent = create_agent(make_llm(api_key, effort="low"), tools=[], response_format=fmt)
            out = agent.invoke({"messages": [HumanMessage(MESSAGE)]})
            show(name, f"OK  {out.get('structured_response')}")
        except Exception as e:  # noqa: BLE001
            show(name, f"FAILED {type(e).__name__}: {str(e)[:200]}")

    print("\nQ5 fallbacks accepted?")
    try:
        msg = make_llm(api_key, effort="low", betas=[FALLBACK_BETA], model_kwargs={"fallbacks": "default"}).invoke("Say OK.")
        show("fallbacks='default'", f"OK  stop_reason={msg.response_metadata.get('stop_reason')} "
             f"model={msg.response_metadata.get('model_name') or msg.response_metadata.get('model')}")
    except Exception as e:  # noqa: BLE001
        show("fallbacks='default'", f"FAILED {type(e).__name__}: {str(e)[:200]}")
    show("refusal detection", "msg.response_metadata['stop_reason'] == 'refusal' "
         "(+ 'stop_details'); a refusal cannot be triggered on demand, so this is read from the library source")


if __name__ == "__main__":
    part_a()
    if "--offline" in sys.argv:
        sys.exit(0)
    if not settings.anthropic_api_key:
        print("\nNo ANTHROPIC_API_KEY in .env: skipping part B (live calls).")
        sys.exit(0)
    part_b(settings.anthropic_api_key)
