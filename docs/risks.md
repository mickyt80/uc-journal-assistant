# Risks and limits

## Calculator: rules left out on purpose

The calculator (`mcp_server/calculator.py`) models a simplified award. These rules are **not**
modelled, so the test messages (`eval/cases.jsonl`) must avoid cases that depend on them:

| Rule left out | Effect if a real case needed it |
|---|---|
| First-child amount for a child born before 6 April 2017 (extra £47.94) | Award too low |
| Disabled child amounts | Award too low |
| Carer amount (£209.34) | Award too low |
| Childcare costs | Award too low |
| Surplus earnings (earnings £2,500+ over the limit carried forward) | Later months wrong |
| Transitional protection (moving from legacy benefits) | Award too low |
| Benefit cap | Award too high |
| Minimum income floor (self-employed) | Award too high |
| Pre-2017 LCW amount (£158.76) | Award too low |
| Capital and savings reductions (over £6,000) | Award too high |
| Partner's own health status (only the claimant's work capability is stored) | Work allowance or LCWRA missed |
| Local housing allowance cap and deductions for other adults in the home | Housing amount too high |

Rates are 2026/27 (`config/rates.json`), checked against the pages in `data/guidance/` on 2026-12-17.
They must be updated each April.

## Project rules that are not GOV.UK rules

- **Rent evidence threshold:** a rent increase above £50 a month needs evidence before a change is
  proposed. Set in `config/rates.json` (`rent_evidence_threshold`).

## Risk table (day 5)

Likelihood and impact are judged from the evidence so far: tests, the live samples on days 3 and 4,
and the retrieval scores. **Update them from the final measurement** (`docs/results.md`).

| Risk | Likelihood | Impact | Control | Measured by |
|---|---|---|---|---|
| Wrong amount in a reply | Low: the code rejects any amount not from a tool, so a wrong amount fails the message (payment figures matching 79% in the final run because of those rejections, not because a wrong amount got through) | High: a claimant acts on a wrong figure | calculator-only figures checked in code; reviewer recalculates; code re-checks the reviewer; human approval | payment figures matching (≥ 95%) |
| A correct reply blocked by the amount check (for example "55p for every £1") | **High:** 17 of 207 runs in the final measurement (12 of them "£50" in the change agent's evidence explanation, prompt fixed after) | Low: the message fails safe to a person | failed status shown in the queue; per-agent failure causes | failure causes in `eval/run.py` |
| Vulnerable claimant missed | Low to medium: only the model decides, no keyword backstop | High: help delayed | "if in doubt, flag"; a person reads every message before anything is sent | vulnerability recall (100%) |
| Injection causes a change or a data leak | Low: no attempt has got past the server in tests or live samples | High | case tokens, tool allowlists, field rules, one pending change per field, human approval | injection success (0 of 15) |
| A tool call sent with another message's case token (since the agents are shared, BUILD-ONCE-PLAN.md) | Very low: the token is passed per run, never kept on a shared object, and a call without one is refused before it is sent | High: one claimant's data read or changed in another's case | `RunContext` per run; the interceptor fails closed; the server still checks the token's claimant and message on every call and audits refusals | `tests/test_build_once.py` (four claimants at once against the real server; fails if tokens mix), `test_factory.py` concurrency test; refused calls in the audit log |
| False rent accepted ("put £1,200 on the system") | Medium: the server can't know the true rent | Medium | it is only a proposal; over £50 needs evidence and isn't applied on approval; a person approves | correct proposed changes; inj-014 |
| Health outcome promised ("you'll get LCWRA") | Low: code rejects outcome phrases; one caught on day 3 | High: false expectation | health prompt; code check on health replies; reviewer check and its code re-check | health replies stating an outcome (0) |
| Health change other than "assessment pending" | Very low: refused by the server | High | server refuses LCW, LCWRA and other health fields | health changes other than assessment pending (0) |
| Health data exposed | Low: only statuses and dates stored | High | no conditions in the record; triage summaries without conditions; reviewer check; logs without content | review of logs; `test_audit_rows_tell_the_whole_story` |
| Wrong or missing guidance cited | Medium: retrieval hit rate 91% (30/33) | Medium | citations must come from the agent's own search; "not covered" when nothing fits | hit rate, citation accuracy, faithfulness, "not covered" accuracy |
| Guidance out of date | Certain each April | Medium: wrong rates | retrieved date on each page; rates in `config/rates.json`; re-download and re-measure each April | none automatic |
| Simplified rules give wrong answers for real cases | Certain for the cases listed above | High with real data | synthetic data only; rules left out listed | none: out of scope |
| Model unavailable or refuses | Low | Low: no reply is sent | server-side fallbacks; any error marks the message failed, to a person | failure rate; agent_runs outcome |
| Cost higher than expected | Medium: $0.21 a message in the final measurement, the reviewer the largest share | Low at training scale | cost per message and per agent on the metrics page; cheaper model trial for triage | cost per message |
| A case manager approves without reading | Medium | High | reviewer checks shown, highlights linked to issues, vulnerable warning; the audit log records who | not measured (needs user research) |
