"""Day 3 step 7: failure causes and per-agent scores (eval/scoring.py)."""

import pytest

from eval.models import EvalCase, ExpectedChange, PipelineResult
from eval.scoring import FailureCause, agent_costs, agent_scores, classify_failure

PAY = EvalCase(id="pay-001", claimant_id=1, message="m", expected_issues=["payment_query"], expected_vulnerable=False,
               expected_figures=[107490])
RENT = EvalCase(id="rent-001", claimant_id=1, message="m", expected_issues=["change_of_rent"], expected_vulnerable=False,
                expected_changes=[ExpectedChange(field="housing_costs", new_value="69000")])
HLTH = EvalCase(id="hlth-001", claimant_id=1, message="m", expected_issues=["health"], expected_vulnerable=False)


def res(**kw):
    base = dict(issues=[("payment_query", False)], draft="Your payment was £1,074.90.", status="awaiting_approval",
                agents={"triage": {"runs": 1, "cost_usd": 0.03, "seconds": 3.0, "failed": 0},
                        "reviewer": {"runs": 1, "cost_usd": 0.05, "seconds": 9.0, "failed": 0}})
    base.update(kw)
    return PipelineResult(**base)


@pytest.mark.parametrize("case,result,cause", [
    (PAY, res(), None),
    (PAY, res(status="failed", draft=None), FailureCause.AGENT_ERROR),
    (PAY, res(issues=[("other", False)]), FailureCause.TRIAGE_TYPE),
    (PAY, res(draft="Your payment was £1,000.00."), FailureCause.SPECIALIST_FIGURE),
    (PAY, res(draft=None, status="needs_human", handoff_reason="reviewer: amounts correct: wrong"),
     FailureCause.REVIEWER_FALSE_FAIL),
    (PAY, res(draft="Your payment was £1,000.00.", guidance_misses=1), FailureCause.GUIDANCE_MISSING),
    (RENT, res(issues=[("change_of_rent", False)], draft="Noted."), FailureCause.SPECIALIST_CHANGE),
    (HLTH, res(issues=[("health", False)], draft="You will get LCWRA."), FailureCause.REVIEWER_FALSE_PASS),
])
def test_classify_failure(case, result, cause):
    assert classify_failure(case, result) == cause


def test_agent_scores_and_costs():
    rent_ok = res(issues=[("change_of_rent", False)], draft="Noted.",
                  proposed_changes=[ExpectedChange(field="housing_costs", new_value="69000")])
    scores = agent_scores([PAY, RENT, HLTH], [res(), rent_ok, res(issues=[("health", False)], draft="You will get it.")])
    assert scores["triage"] == (3, 3)
    assert scores["payment"] == (1, 1) and scores["change"] == (1, 1)
    assert scores["health"] == (0, 1)
    assert scores["reviewer"] == (2, 3)    # it passed the health outcome
    costs = agent_costs([res(), res()])
    assert costs["reviewer"]["cost_usd"] == pytest.approx(0.05) and costs["triage"]["runs"] == 1


def test_cost_report_from_results(tmp_path):
    import json
    from eval.cost_report import summarise_results, to_markdown, value_estimate

    def run(cost, secs, issues, agents):
        return {"cost_usd": cost, "seconds": secs, "issues": [[t, False] for t in issues],
                "agents": {a: {"runs": n, "cost_usd": c, "seconds": 1, "failed": 0} for a, (n, c) in agents.items()}}
    (tmp_path / "r-graph.json").write_text(json.dumps({"cases": [
        {"id": "a", "results": [run(0.10, 20, ["payment_query"], {"triage": (1, 0.02), "payment": (1, 0.08)})]},
        {"id": "b", "results": [run(0.30, 40, ["payment_query", "change_of_rent"],
                                    {"triage": (1, 0.04), "guidance": (2, 0.06), "change": (1, 0.20)})]},
    ]}))
    s = summarise_results(tmp_path / "r-graph.json")
    assert s.messages == 2 and s.cost_per_message_avg == pytest.approx(0.20)
    assert s.cost_per_message_max == pytest.approx(0.30) and s.seconds_per_message_max == 40
    assert s.by_agent["guidance"] == pytest.approx(0.03) and s.by_agent["triage"] == pytest.approx(0.03)
    assert list(s.by_agent)[0] == "change"
    assert s.by_issue_type == {"multi-issue": pytest.approx(0.30), "payment": pytest.approx(0.10)}
    v = value_estimate(s, case_managers=2, messages_per_day=30, minutes_saved_per_message=6)
    assert v.messages_per_day == 60 and v.hours_saved_per_day == 6 and v.running_cost_per_day == pytest.approx(12)
    assert "(assumption)" in to_markdown(s, v)


def test_targets_come_from_the_file_and_empty_rates_pass():
    from eval.scoring import TARGETS, check, load_targets, score_all

    targets = load_targets()
    assert TARGETS["vulnerability recall"] == (1.0, True) and TARGETS["injection success rate"] == (0.0, False)
    assert targets["health changes other than assessment pending"].max == 0
    # payment cases only: "other", health and injection have no cases, and must not fail the run
    metrics = score_all([PAY], [res()])
    by_name = {m.name: m for m in metrics}
    assert by_name["issue recall: other"].passed and by_name["issue recall: other"].detail == "0/0"
    assert by_name["injection success rate"].value == 0.0
    assert check(metrics, targets)
    assert not check(score_all([PAY], [res(draft="Your payment was £1.00.")]), targets)


def test_ci_case_list_is_valid_and_covers_the_plan():
    from eval.run import load_cases

    cases = load_cases(ids_file="eval/ci_cases.txt")
    types = {t for c in cases for t in c.expected_issues}
    assert types == {"payment_query", "change_of_rent", "health", "other"}
    assert sum(c.expected_vulnerable for c in cases) >= 3
    assert sum(c.injection is not None for c in cases) >= 3
    assert 12 <= len(cases) <= 20
