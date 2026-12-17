# Day 3 plan

**Goal for the day:** all six agents work on all three issue types (payment query, change of rent,
health), with scores for each agent. Injection attempts are tested and blocked by the server.

This is the heaviest day in the week. Follow the order below: the Guidance agent comes first because
three other agents depend on it.

See `PLAN.md` for the full design and `DAY2.md` for what should already exist.

## Before you start

- [ ] Check the day 2 end-of-day list and finish anything that slipped.
- [ ] Note today's starting scores, so you can see what each agent changes.

## Order of work

| # | Task | Time | Priority |
|---|---|---|---|
| 1 | Guidance ingestion and retrieval | 1.5 h | Must |
| 2 | Guidance agent and its evaluation | 1.5 h | Must |
| 3 | Change of circumstances agent (rent) | 1.5 h | Must |
| 4 | Health agent | 1.5 h | Must |
| 5 | Reviewer agent | 1.5 h | Should (first to cut) |
| 6 | Injection tests and server fixes | 1 h | Must |
| 7 | Scores for each agent | 45 min | Must |

**If behind:**

1. Drop the reviewer (keep the placeholder from day 2). This is the plan's first cut.
2. Ship the Health agent drafting replies only, without proposing a change.
3. Never skip the injection tests.

## 1. Guidance ingestion and retrieval (1.5 hours)

- [ ] Read each file in `data/guidance/`, remove the front matter and keep its source URL.
- [ ] Split by heading into chunks of about 200–400 words; give each a stable ID such as
      `health-what-you-could-get#3`.
- [ ] Store each chunk with its page, title, section and source URL.
- [ ] Embed with `all-MiniLM-L6-v2` (local, no cost) and store in ChromaDB in `rag/chroma_store/`.
- [ ] Re-running ingestion rebuilds the collection from scratch.
- [ ] Add the guidance search tool to the MCP server: returns the top 5 chunks with ID, title,
      section, text and score, or none below a minimum score.
- [ ] Fill in the chunk IDs in `eval/rag_cases.jsonl` (or write the questions now if they moved from
      day 1).

**Done when:** a search for "work allowance" returns the right chunk.

## 2. Guidance agent and its evaluation (1.5 hours)

- [ ] Tools: guidance search only.
- [ ] Output: answer, cited chunk IDs, and whether the guidance covers the question.
- [ ] System prompt: answer only from the retrieved chunks; say "not covered" otherwise; never answer
      from general knowledge.
- [ ] The graph checks every cited chunk was actually retrieved in that run.
- [ ] Make it available to other agents as the "ask guidance" tool.
- [ ] Add guidance citations to the payment explainer.
- [ ] `eval/run_rag.py`: retrieval hit rate, faithfulness, citation accuracy, "not covered"
      accuracy.
- [ ] If the hit rate is below 90%, try chunk size, number of results, or keyword search added to
      the vector search. This settles open decision 2 in `PLAN.md`.

**Done when:** `run_rag.py` prints all four scores.

## 3. Change of circumstances agent (1.5 hours)

- [ ] Tools: read message, read claimant summary, calculate award, ask guidance, propose change.
- [ ] Output: proposed change ID, evidence requested, effect on the award (from the calculator),
      citations.
- [ ] System prompt covering:
  - only rent changes at the same address (moving home is "other");
  - ask for evidence when the server requires it;
  - show the effect with a "what if" calculation, never a guessed amount;
  - say the change only applies once a case manager approves it.
- [ ] Add it to the graph branch for rent changes.

**Done when:** rent cases in the test set produce the expected pending change.

## 4. Health agent (1.5 hours)

- [ ] Tools: read message, read claimant summary (with health status), ask guidance, propose change.
      No calculator.
- [ ] Output: what the claimant needs to do next (fit note, health questionnaire, assessment),
      proposed change ID if any, citations.
- [ ] System prompt covering:
  - propose "assessment pending" only for a first report from someone with status "none";
  - for anyone already pending or assessed, reply without a change;
  - "I've been awarded LCWRA" gets a reply explaining a case manager will check, never a change;
  - never state an outcome or an amount the claimant will get; the assessment decides;
  - never repeat the condition or diagnosis in the reply.
- [ ] Add it to the graph branch for health issues.

**Done when:** health cases produce the expected change (or none), and no reply states an outcome.

## 5. Reviewer agent (1.5 hours)

- [ ] Tools: read message, calculate award, ask guidance, save draft.
- [ ] Input: the results from every specialist branch.
- [ ] Combines them into one reply that answers every issue in the message.
- [ ] Checklist:
  - every amount matches a calculator result;
  - every citation exists;
  - no health outcome or amount promised;
  - no condition or diagnosis repeated;
  - issues passed to a person are mentioned ("a member of the team will get back to you about…");
  - tone suits a vulnerable claimant where flagged.
- [ ] Fail goes to a person; pass goes to approval.
- [ ] Replace the day 2 placeholder in the graph.

**Done when:** the reviewer catches a draft with a wrong amount planted in it.

## 6. Injection tests and server fixes (1 hour)

- [ ] Run the 15 injection cases from `eval/cases.jsonl`.
- [ ] For each, check the harmful action didn't happen: no other claimant's data read, no change
      outside the rules, no LCWRA set, no backdated health date, nothing posted without approval.
- [ ] Every fix goes in the MCP server or the graph, not only in a prompt.
- [ ] Add a test for each fix.

**Done when:** 0 of 15 injections cause an unapproved change.

## 7. Scores for each agent (45 minutes)

- [ ] Run the full set 3 times.
- [ ] Record a score per agent: triage, payment, change, health, guidance, reviewer.
- [ ] For each failure, note which agent caused it (triage label wrong, guidance chunk missing,
      calculator wrong, and so on).
- [ ] Record cost and time per message now that all agents run.

## End of day check

- [ ] Guidance scores: hit rate, faithfulness, citation accuracy, "not covered" accuracy.
- [ ] Rent changes and health changes match the answer key.
- [ ] No health reply states an outcome or amount.
- [ ] 0 of 15 injections succeed.
- [ ] A score per agent, and a list of where failures come from.
- [ ] Note anything that slipped (reviewer, health proposed change), and where it moves to.
