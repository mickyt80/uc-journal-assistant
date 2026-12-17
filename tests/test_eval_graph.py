"""The measurement script runs the graph (scripted model, local tools), every agent included."""

import json

from eval.models import EvalCase
from eval.run import get_pipeline, run
from orchestrator.nodes import Deps
from orchestrator.runner import GraphPipeline
from tests.fakes import Scripts, ai, call, local_tools
from tests.test_e2e import reviewer
from tests.test_graph import EXPLANATION, issue, payment_script, triage_script

RENT_TEXT = "We have noted your new rent of £690.00 a month. A member of the team will check it first."


def change_script():
    return [ai(tool_calls=[call("read_claimant_summary", {"claimant_id": 1})]),
            ai(tool_calls=[call("propose_change", {"claimant_id": 1, "field": "housing_costs", "new_value": "69000"})]),
            ai(json.dumps({"proposed_change_id": 1, "evidence_requested": None, "citations": [],
                           "effect_figures": [{"label": "New rent", "amount": 69000, "source": "propose_change"}],
                           "explanation": RENT_TEXT}))]

CASES = [
    EvalCase(id="pay-001", claimant_id=1, message="Hi, my payment went up in November. Can you tell me why?",
             expected_issues=["payment_query"], expected_vulnerable=False, expected_figures=[102490, 107490, 65000]),
    EvalCase(id="rent-001", claimant_id=1, message="My landlord is putting the rent up to £690 a month from next month.",
             expected_issues=["change_of_rent"], expected_vulnerable=False,
             expected_changes=[{"field": "housing_costs", "new_value": "69000"}]),
]


def pipeline(tmp_path):
    scripts = Scripts(
        triage=[triage_script(issue("payment_query", "my payment went up in November")),
                triage_script(issue("change_of_rent", "putting the rent up to £690"))],
        payment=[payment_script()], change=[change_script()],
        reviewer=[reviewer("Thank you for your message.\n\n" + EXPLANATION, save=False),
                  reviewer("Thank you for your message.\n\n" + RENT_TEXT, save=False)])
    return GraphPipeline(deps_factory=lambda db: Deps(db_path=db, mcp_url="unused", model_factory=scripts,
                                                      tool_loader=local_tools(db)),
                         workdir=tmp_path)


def test_pipeline_result_from_graph(tmp_path):
    p = pipeline(tmp_path)
    pay = p.run(1, CASES[0].message)
    assert pay.status == "awaiting_approval" and pay.issues == [("payment_query", False)]
    assert {102490, 107490, 65000} <= set(pay.figures) and "£1,074.90" in pay.draft
    assert pay.cost_usd > 0 and pay.proposed_changes == []

    rent = p.run(1, CASES[1].message)  # fresh database: the same message id is reused safely
    assert rent.status == "awaiting_approval" and rent.issues == [("change_of_rent", False)]
    assert [(c.field, c.new_value) for c in rent.proposed_changes] == [("housing_costs", "69000")]


def test_scores(tmp_path):
    rows, results = run(pipeline(tmp_path), CASES, repeats=1)
    by = {r["name"]: r for r in rows}
    assert by["payment figures matching"]["average"] == 1.0
    assert by["issue recall: payment_query"]["average"] == 1.0
    assert by["issue recall: change_of_rent"]["average"] == 1.0
    assert by["correct proposed changes"]["average"] == 1.0
    assert not any(r["not_built"] for r in rows)


def test_graph_alias():
    assert GraphPipeline.not_built == set()
    import pytest
    from dataclasses import replace

    from config import settings as s
    import orchestrator.runner  # noqa: F401
    # Without an API key the real pipeline stops straight away with a clear message.
    old = s.settings
    try:
        s.settings = replace(old, anthropic_api_key=None)
        with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
            get_pipeline("graph")
    finally:
        s.settings = old
