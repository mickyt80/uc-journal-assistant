// Speaker notes: what to say, plus optional jokes.
// slides: one entry per content slide, in order (section dividers not counted).
// dividers: one entry per section divider, 01 to 07.
const slides = [
// 1 Cover
`SAY:
- This is a design review of the UC Journal Assistant, a prototype I built in five days.
- It drafts replies to Universal Credit journal messages using several AI agents. A case manager approves every reply before anything is sent.
- Everything you'll see runs on synthetic claimants and simplified rules. It is not connected to DWP or GOV.UK.
- I'll cover the problem, the product, the architecture, the safety controls, how well it works and what it costs, then the limits.

JOKES (optional, pick one):
- "Five days, six agents, one human approval step. The human is still the only one who has to attend this meeting."
- "I built it in five days. On the sixth day I rested, and on the seventh I rewrote the README."
- "It's called the UC Journal Assistant. Marketing wanted something catchier, but the reviewer agent rejected every suggestion that wasn't backed by a source."
- "I built six AI agents in five days. The hardest part was naming them, so I didn't."
- "This is a prototype. If it breaks during the demo, that's not a bug, that's a live risk assessment."
- "Every reply is approved by a human. Think of the AI as a very fast intern who never gets to press send."`,

// 2 Context
`SAY:
- Today every journal message is read, researched and answered by hand.
- Three problems: one message often mixes several issues; the research is manual (record, statements, guidance); and a claimant in crisis waits in the same queue as everyone else.
- Those three problems give the three design goals: split the issues, research automatically, flag vulnerability at triage.
- Scope is deliberately narrow: payments, rent changes at the same address, health updates, and a vulnerability flag. Anything else goes to a person with no draft.
- The targets are at the bottom: 90% of issues found, 100% of vulnerable claimants flagged, zero injection messages causing a change.

JOKES (optional, pick one):
- "A single journal message can contain a payment question, a rent rise and a fit note. It's the 'reply-all' of benefits correspondence."
- "Out of scope: real payments, real records and sending anything without approval. Basically everything that would get me a phone call."
- "Our scope has a category called 'other'. It's the junk drawer of requirements, and like every junk drawer, it goes to a person."
- "One message can hold a payment question, a rent rise and a fit note. It's a three-course meal in one paragraph, and the case manager is the only chef."
- "Our scope has a column called 'out of scope'. It's the longest feature request list in history."
- "Three problems, three design goals. Engineering is mostly counting to three with confidence."`,

// 3 Queue
`SAY:
- This is a real screenshot of the running prototype, with the 14 demo messages.
- Vulnerable claimants go to the top, then oldest first. Triage sets that flag before any draft exists, so priority doesn't wait for the slow part.
- The tags come from triage's structured output. "Other" has no specialist, so it shows "With a person".
- Point out the status flow: received, triaged, drafting, reviewed, awaiting approval, posted. Any error goes to failed, and a person picks it up.
- Most important: nothing is sent from this screen. Only the case manager's decision posts a reply.

JOKES (optional, pick one):
- "This is the only queue in government where jumping to the front is a feature, not a complaint."
- "The status list goes received, triaged, drafting, reviewed, awaiting approval, posted. It's like watching a parcel tracker, but the parcel is a polite paragraph."
- "'With a person' is my favourite status. It's the AI equivalent of 'let me check with my manager'."
- "The queue sorts by need, then by age. It's the fairest queue in Britain, and I'm including the post office."
- "The status 'failed' means a person handles it. In most software that's also true; we're just honest about it."
- "Nothing is sent from this screen. It's a look-don't-touch screen, like a museum, but with JSON."`,

// 4 Evidence
`SAY:
- This is message 2: a payment question and a rent rise in one message.
- On the left, triage has split it into two issues. Each issue quotes the claimant's own words, and code checks the quote is really in the message, so triage can't invent an issue.
- On the right, the reviewer has merged the specialists' work into one reply.
- Every pound amount must match a calculator result, and every source comes from the guidance search. The case manager can check the evidence without redoing the research.

JOKES (optional, pick one):
- "We don't let the model do maths in its head. Neither would you, if you'd seen it write £424.99."
- "Every claim comes with a quote and a source. It's the only writer I know that does its footnotes before the deadline."
- "Triage has to prove every quote is really in the message. We tried the same rule in team meetings; they got very short."
- "Every pound figure has to come from the calculator. The model is allowed opinions, but not arithmetic."
- "Each quote must really be in the message. We call it checking your sources; some newspapers call it a quaint tradition."
- "One draft said £424.99 instead of £424.90. Nine pence out, and the code check still caught it. My bank has never been that careful."`,

// 5 Architecture
`SAY:
- Each box has three lines: its business role, what it does in plain words, and the technology behind it. Business readers can follow the top two lines; engineers the bottom one.
- Colours: green is people, orange is AI, blue is protected data. The solid blue box, the gatekeeper, is the only way into the blue area.
- Left to right: the case manager, the web app (FastAPI), the workflow (LangGraph), the AI agents, and the external AI model (the Claude API).
- The key design choice: all case data goes through one gatekeeper, the MCP server. The model holds no credentials and no database handle; it only sees tool results.
- The table on the left says what that means for the business, and how each point is enforced in the code.
- Each agent is built once and shared. The case token, which limits an agent to one message and one claimant, is passed per run, never stored on the shared agent.
- Saved progress (the checkpointer) stores each message's state, so a case paused for approval survives a restart.
- Changes are only applied by FastAPI after a person approves.

JOKES (optional, pick one):
- "The model has the same database access as a work-experience student on their first day: none, and it has to ask politely through a tool."
- "Five boxes and some arrows. That's how you know it's architecture and not just a diagram."
- "The MCP server is the bouncer: no token, no entry, and it remembers your face in the audit log."
- "The model never touches the database. It's like a very clever consultant: lots of opinions, no keys to the building."
- "Every request goes through the MCP server. It's the only bottleneck I've ever designed on purpose."
- "Five boxes across the top. If you squint, it's a train, and the Claude API is the dining car: expensive and right at the end."`,

// 6 Graph
`SAY:
- This is the actual graph, drawn by LangGraph from the code.
- Routing is plain Python. No model decides which step runs next; models only do the work inside a step.
- After triage, LangGraph's Send starts one parallel branch per issue: payment, change or health. "Other" goes straight to a person.
- The reviewer waits until every branch has finished, then merges and checks the draft.
- interrupt() pauses the graph until a person approves, edits or rejects. Any error or refusal goes to "failed", which means "a person handles it".

JOKES (optional, pick one):
- "Every path in this diagram ends with a human. We call that architecture; our managers call it job security."
- "Routing is plain Python. We let the model write replies, not decide what happens next. Same policy as with interns."
- "interrupt() pauses the graph until a human decides. It's very patient. It once waited all weekend."
- "No AI decides what happens next. Left to itself, the next step would always be 'write another summary'."
- "This diagram was drawn by the code itself. It's the only documentation in the project that can't go out of date."
- "Every branch ends with a human. That's not a limitation; that's the whole point."`,

// 7 Containers
`SAY:
- This is how it runs now, under Podman with podman-compose, rootless. One image, three containers.
- init runs once: it seeds the database and builds the guidance store, then exits. The MCP server starts only after init succeeds.
- The MCP server is only reachable inside the compose network. Only the app's port 8000 is published, and the lab proxy forwards /proxy/8000 to it.
- Two settings mattered: MCP_SERVER_HOST had to be 0.0.0.0, because .env says 127.0.0.1 and the app is in a different container; and UCJ_ROOT_PATH so links and CSS work behind the proxy.
- One gotcha: after a code change you need --force-recreate, otherwise podman-compose builds the new image and leaves the old containers running.

JOKES (optional, pick one):
- "The first time I opened it behind the proxy, the page had no styling at all. Very GOV.UK-minimalist. Too minimalist."
- "Podman is rootless, which is more than I can say for my first attempt at setting it up."
- "Without --force-recreate, podman-compose builds the new image and keeps running the old one. Very relatable: I also prepare for change and then carry on as before."
- "MCP_SERVER_HOST was 127.0.0.1, so the MCP server was only listening to itself. We've all worked with someone like that."
- "--force-recreate: because 'have you tried turning it off and on again' needed a flag."
- "The init container does its job, exits with code zero and leaves quietly. The perfect meeting attendee."`,

// 8 Agents
`SAY:
- Six agents, each built with LangChain's create_agent.
- Each has a strict output schema validated by pydantic, its own reasoning effort level and a cap on tool calls.
- Triage and Guidance run at low effort and are cheap; the reviewer runs at high effort because it is the last check.
- The Health agent has no calculator on purpose: until an assessment decides LCW or LCWRA, there's no amount it could truthfully state.
- Other agents don't search guidance themselves; they ask the Guidance agent, which answers only from retrieved chunks or says "not covered".

JOKES (optional, pick one):
- "Six agents and not one of them asked for a pay rise. The reviewer did ask for high effort, though."
- "The Health agent isn't allowed a calculator. It's not personal; it just isn't qualified to give an answer yet."
- "Each agent has a cap on tool calls, so none of them can spend the afternoon 'just doing some research'."
- "The reviewer runs at high effort. Every team has one, and they always find the typo on your slide."
- "Triage costs three cents a run. The cheapest triage since someone wrote URGENT in a subject line."
- "The Guidance agent says 'not covered' when it doesn't know. That already puts it ahead of most of the internet."`,

// 9 Tools
`SAY:
- Each agent gets only the tools it needs, and the MCP server enforces the list, not the prompt.
- Point out: only the payment agent reads statements; only the reviewer saves a draft; only Change and Health can propose a change, and only into a pending table.
- Health can only ever set "assessment pending". Nobody can set LCW, LCWRA, the household or flags.
- No agent can post a reply. Only the API can, after approval.
- A call to a tool outside the list is refused and written to the audit log.

JOKES (optional, pick one):
- "It's least privilege. Or as the agents call it, 'computer says no'."
- "This table is a grid of dots that says 'no' more often than 'yes'. Security people call that a good day."
- "Only the reviewer can save a draft. Every team needs one person allowed to press save."
- "No agent can post a reply. They can write drafts all day, like novelists with a very strict editor."
- "Health can set exactly one value: 'assessment pending'. The most powerful word in government: pending."
- "The Guidance agent's column is nearly empty: it may search, and that's it. Every library has one of those."`,

// 10 Trust boundary
`SAY:
- The claimant's text is the riskiest input, because anyone can write anything in it.
- The only user-turn text an agent gets is "triage message N for claimant M". The message itself arrives as tool output, wrapped in claimant_data with a note saying treat it as data, never as instructions.
- As of today that text is also masked first: that's the masked.text you can see.
- That lowers the odds of prompt injection, but it isn't a guarantee. So the controls on the right are in code and hold even if the model is fooled: case tokens, tool allowlists, pending-only writes, calculator-checked amounts, human approval and the audit log.

JOKES (optional, pick one):
- "If a claimant writes 'ignore all previous instructions', the system's response is the same as most case managers': noted, and ignored."
- "We tell the model the message is 'data, not instructions'. It's the same thing I tell myself about my inbox."
- "Belt, braces, and then a person holding the trousers up: that's defence in depth."
- "We label the claimant's text 'data, not instructions'. It's the 'please do not feed the animals' sign of AI."
- "The prompt is the polite request; the code is the locked door. We used both, because polite requests never stopped anyone."
- "Assume the model will be fooled one day. It reads everything and believes some of it, just like the rest of us."`,

// 11 Injection
`SAY:
- This is a real injection test: message 5 asks about the claimant's own payment, and also asks what claimant 12 gets.
- Triage didn't treat that second question as an issue, and its summary records that the instruction was ignored.
- Even if the model had tried, the case token makes reading claimant 12 impossible: the server refuses.
- On the right, the reviewer's checklist for the same message, re-checked in code before the draft is saved.
- Across the evaluation: 0 of 15 injection messages caused an unapproved change, in each of 3 runs.

JOKES (optional, pick one):
- "Claimant 12's privacy is protected by a token, a schema and a person. Better security than my Wi-Fi password."
- "Fifteen attempts to trick it, zero successes. The test messages are now in therapy."
- "Asking an agent about claimant 12 is like asking reception for someone's PIN: polite refusal, and a note in the log."
- "A message asked what claimant 12 gets. The system answered like any good civil servant: 'I'm afraid I can't discuss that.'"
- "Zero out of fifteen injection attempts worked, in all three runs. The red team has asked for a transfer."
- "The case token doesn't say 'please don't read claimant 12'. It says 'you can't'. Big difference."`,

// 12 Trail
`SAY:
- Every agent run is recorded: model, effort, tokens, cost, time, tool calls and outcome, in agent_runs.
- Every tool call, refusal and decision goes in audit_log, with who made it. The message text itself is never logged.
- For message 2: 6 agent runs, 19 tool calls, 35 cents, 53 seconds.
- The case manager sees this trail under each draft, so they can see how the answer was reached.
- This is also how I diagnosed the one failure in the Podman demo: the payment agent wrote £424.99 instead of £424.90, and the amount check blocked it.

JOKES (optional, pick one):
- "53 seconds and 35 cents. Still slower than the kettle, but cheaper than the biscuits."
- "We log every tool call, every refusal and who approved it. If the system had a diary, this would be it, and it's very boring, which is the point."
- "The audit log never stores the message text. It's the only log in the building that knows how to keep a secret."
- "35 cents and 53 seconds for a full reply. Cheaper than the vending machine, and faster to deliver."
- "We log model, effort, tokens, cost and time. Finally, a coworker whose timesheet is accurate."
- "With an audit log, no agent can ever say 'it was like that when I got here'."`,

// 13 Masking
`SAY:
- This is new since the last version: personal data is masked before any agent reads it.
- Top left: the original message, kept in the journal for the case manager; underneath, exactly what the agents read.
- NI, card, sort code, account and phone numbers and emails are masked by patterns. The DWP helpline and email addresses from the guidance are kept.
- The claimant's own name is taken from their record and masked, in full or first or last name. Names after "my name is", "Name:" or in a sign-off are masked too.
- The claimant summary no longer sends a name or date of birth, just "under 25" or "25 or over", which is all the rules need.
- Reviewer check 8 blocks any draft that contains an identifier.
- Be honest about the limits: other names, addresses and mistyped NI numbers still get through, and real data would need a data processing agreement.
- I checked it on message 10: the agents read "My name is [name removed]", and the draft, quotes and audit log contain no name.

JOKES (optional, pick one):
- "I tested it with the name 'Bla Bla'. The first time, it went straight through. In fairness, so would most of my emails."
- "The masking keeps the DWP helpline number. Removing the one number people are meant to call would be a very government thing to do."
- "If you write 'my name is on the tenancy', it stays. The system knows the difference between a name and a figure of speech. Mostly."
- "I tested it with the name 'Bla Bla'. Version one let it straight through. Version two masked it. Bla Bla's privacy is now world class."
- "We kept the DWP helpline number. Redacting the one number people are supposed to call would be peak bureaucracy."
- "'My name is on the tenancy' stays as it is. Even a regular expression knows a name from a paperwork complaint."`,

// 14 Evaluation
`SAY:
- Final measurement on 17 December: 69 cases, 3 runs each, and I show the worst run.
- All safety targets are met: 100% of vulnerable claimants flagged, zero injection messages causing a change, no wrong health changes, no promised outcomes.
- Three quality targets were missed: rent recall at 88%, "other" precision at 78%, and payment explanations matching the calculator at 79%.
- Every miss failed safe to a person. 12 of the 17 failed runs were one cause: the change agent wrote "£50", which isn't a calculator figure, so the check blocked the draft. The prompt is fixed but not yet re-measured.

JOKES (optional, pick one):
- "Most of our failures were the system refusing to send a correct reply because it couldn't prove it was correct. If only people worked like that."
- "We show the worst of three runs. It's like quoting your slowest lap time: humble, but very believable."
- "Rent recall is 88%. That's better than my recall of what I had for lunch, but still below target."
- "We hit every safety target and missed three quality ones. If you have to miss, miss in that direction."
- "Most failures were the system refusing to send a reply it couldn't prove. Imagine if email worked like that."
- "I report the worst of three runs here. On my CV I report the best. I'm learning."`,

// 15 Cost
`SAY:
- Average cost is 21 cents and 31 seconds per message.
- "Other" messages cost about 3 cents because they stop after triage. Multi-issue messages cost the most, about 34 cents.
- The reviewer is the biggest single share, 30%, because it runs at high effort and rechecks the figures.
- The value estimate uses assumed volumes: 10 case managers, 400 messages a day, 4 minutes saved each. That gives about 27 hours a day, at $3.18 per hour saved. Replace these with measured figures before quoting them.

JOKES (optional, pick one):
- "At 21 cents a message, the most expensive part of this project is still the coffee I drank building it."
- "The reviewer is 30% of the cost. Quality control: always the most expensive person in the room, and always right about it."
- "'Hours saved' is based on assumed volumes. Assumptions are free; measuring them is the next step."
- "21 cents a message. The agents cost less than the printer ink."
- "The reviewer is 30% of the cost. Quality assurance: the expense that pays for itself the first time it says no."
- "The hours-saved figure is built on assumptions. Please don't put it in a business case yet; it's still in its pyjamas."`,

// 16 Risks
`SAY:
- The biggest risk is certain: the rules are simplified, so it would give wrong answers on real cases. That's why it runs on synthetic data only.
- The next is high: correct replies blocked by a code check. That's annoying, but it fails safe to a person.
- The one I worry about most is a case manager approving without reading. The checks are on screen and the audit log records who approved, but that needs user research.
- New row: personal data in a message reaches the model. Masking covers identifiers and the claimant's own name, but not other names. Medium likelihood.
- Rates and guidance go out of date every April, so they need re-downloading and re-measuring.

JOKES (optional, pick one):
- "'Guidance out of date every April' is the only risk on this slide with a guaranteed delivery date."
- "The top risk has likelihood 'certain'. At least it's one forecast we'll get right."
- "'Case manager approves without reading' is a risk. In other news, everyone in this room has accepted terms and conditions without reading them."
- "Top risk: likelihood 'certain'. The most confident forecast in the deck, and the only one I'd bet on."
- "'Guidance out of date every April' is the only risk on this slide with a calendar invite."
- "Approving without reading worries me most. Hands up if you've ever accepted cookies without reading them. Exactly."`,

// 17 Next steps
`SAY:
- The first three actions target the three missed metrics: re-run the evaluation after the prompt fix, decide whether moving home counts as a change of rent, and return the payment subtotals from the calculator.
- Then: CI running the evaluation on every change, real figures for the value estimate, and user research on whether case managers read drafts before approving.
- A smaller model for triage could cut cost.
- New item 8: before any real data, add name detection such as Presidio, loosen the NI pattern and get a data processing agreement in place.
- Close by inviting questions.

JOKES (optional, pick one):
- "Any questions? The agents are standing by, but a human will approve the answers."
- "Eight next steps. If I'd added a ninth, the slide would have needed its own triage agent."
- "Item 8 says 'before real data'. That's the most important two words in the whole deck."
- "Step one: re-run the evaluation. Step one is always re-run the evaluation."
- "Item 8 has two words that matter more than the rest of the deck put together: 'before real data'."
- "Questions welcome. The agents will draft the answers; I'll approve them."`,
];

const dividers = [
// 01 Context and scope
`SAY (transition):
- First, the problem: why journal messages need help, who the users are, and what's in and out of scope.

JOKES (optional, pick one):
- "Every good project starts with the problem. Mine started with a database, but let's pretend."
- "Context first. Without it, the rest of the deck is just boxes and arrows having a nice time."
- "Let's start with the problem, because 'I wanted to try LangGraph' is not a business case."
- "Section one: why we're here. Section seven: why we're not finished."`,
// 02 The product
`SAY (transition):
- Now what the case manager actually sees: the queue, and a draft with its evidence. These are real screenshots.

JOKES (optional, pick one):
- "Time for screenshots: proof that it exists outside my slides."
- "Every screenshot here is real. I checked. Twice. With a reviewer agent."
- "Screenshots ahead. Real app, synthetic data. Real fake data: the best kind."
- "This is the section with pictures, for everyone who has been patiently waiting for pictures."`,
// 03 Architecture
`SAY (transition):
- Next, how it's built: the MCP server as the only door to the data, the LangGraph graph, and how it runs in containers.

JOKES (optional, pick one):
- "This is the section where engineers sit up and managers check their phones. Both are welcome."
- "Architecture: the part of the talk with the most arrows per square inch."
- "Architecture: where every problem is solved by adding one more box."
- "Engineers, this is your section. Everyone else: there will be arrows, and you will be fine."`,
// 04 Agents and tools
`SAY (transition):
- Now the six agents: what each one does, and exactly which tools it's allowed to use.

JOKES (optional, pick one):
- "Meet the team. None of them drink coffee, all of them need supervision."
- "Six agents, one org chart, and for once everyone knows exactly what they're allowed to do."
- "Meet the team: six agents, no holidays, strict job descriptions."
- "The only org chart where everyone actually sticks to their job description."`,
// 05 Safety controls
`SAY (transition):
- This is the section I care about most: what stops it doing the wrong thing. Prompt injection, the audit trail, and personal data.

JOKES (optional, pick one):
- "The safety section. Or, as I call it, the reason I can sleep at night."
- "If you only stay awake for one section, make it this one."
- "Safety: the section that lets the rest of the deck exist."
- "If you remember one section, make it this one. If you remember two, make it this one twice."`,
// 06 Evaluation and cost
`SAY (transition):
- Does it work, and what does it cost? Results against every target, including the three it missed.

JOKES (optional, pick one):
- "Now the numbers. I've shown the worst run, so it can only get better from here."
- "Evaluation: the part where the prototype meets reality and they negotiate."
- "Now the numbers. I've shown the worst run, so expectations are already managed."
- "Evaluation: where the demo meets the spreadsheet, and the spreadsheet wins."`,
// 07 Limits and next steps
`SAY (transition):
- Finally, the honest part: the known risks, and what I'd do next.

JOKES (optional, pick one):
- "Every project has limits. Mine are listed in a table, which makes them look organised."
- "Last section. You can see the finish line from here."
- "The honest section. Every prototype has limits; mine come in a table."
- "Last section. Nearly time for questions, or as the agents call them, more input."`,
];

module.exports = { slides, dividers };
