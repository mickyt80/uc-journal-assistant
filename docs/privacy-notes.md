# Personal identifiers and names: masking and the claimant summary

What the agents (and so the model) see of a claimant's personal details, and how to test it.

## What changed

1. **Masking before the agents read a message** (`mcp_server/redact.py`, used by `read_message` in
   `mcp_server/server.py`). These are replaced with a placeholder before any agent sees the text:

   | Kind | Example | Becomes |
   |---|---|---|
   | NI number | QQ 12 34 56 C | `[NI number removed]` |
   | Card number | 4111 1111 1111 1111 | `[card number removed]` |
   | Sort code | 12-34-56, "sort code 123456" | `[sort code removed]` |
   | Account number | 12345678 | `[account number removed]` |
   | Phone number | 07700 900123, +44 7700 900123 | `[phone number removed]` |
   | Email address | alex@example.com | `[email address removed]` |
   | The claimant's own name (from the record) | Alex Marlow, alex marlow, Alex, Marlow | `[name removed]` |
   | A name the claimant introduces | "my name is Bla Bla", "my partner's name is Sam Jones", "I'm called Jo", "Name: Kit Varley" | `my name is [name removed]` |
   | A name in a sign-off | "Thanks, Alex", "Kind regards\nSam Jones" | `Thanks, [name removed]` |

   The journal keeps the original, so the case manager still sees what the claimant wrote. The
   MCP server (`read_message`) and the graph (triage's quote check) both call
   `masked_message(conn, body, claimant_id)`, which looks up the claimant's name, so they always
   mask the same way and no identifier reaches the checkpoints or `issues.quoted_span`.

   Names after "my name is" are often written in lower case, so the words after the phrase are taken
   whatever their case, up to three of them, stopping at common words: "my name is on the tenancy"
   masks nothing. A sign-off name must be capitalised and end the line ("Thank you for your help"
   masks nothing). When something was masked, `read_message` adds a `removed`
   note telling the agent not to ask for it in the reply.

   Public contact details that appear in the guidance pages (the Universal Credit helpline
   0800 328 5644, the DWP email addresses) aren't personal: they are left alone.

2. **Less from the claimant record.** `read_claimant_summary` no longer sends the name or the dates
   of birth. The household is sent as `single_or_couple`, `age_band` (and `partner_age_band`):
   "under 25" or "25 or over", the only thing about age the rules use. The band is worked out for
   the same date the calculator uses (the day after the latest statement), so the two agree; the
   calculator still reads the dates of birth itself, on the server.

3. **A reviewer check: "no personal identifiers".** The eighth item on the reviewer's checklist
   (`agents/prompts/reviewer.md`), and re-checked in code (`check_review` in `agents/reviewer.py`)
   with the same patterns: a draft with an NI, bank, card or phone number or an email address goes
   to a person, not to approval. The guidance's public contacts are allowed.

## Limits

- **Patterns, not understanding.** Other people's names written any other way ("my partner Sam
  moved in", "I spoke to Dana at the jobcentre"), addresses, dates of birth written in words, and
  other free-text details are not masked. Catching those needs a named-entity tool (for example
  Presidio) or acceptance under the data processing agreement with the model provider.
- **NI numbers must have the real shape:** two letters, six digits, one letter A-D. A mistyped
  number such as `SJ123456AA` (two letters at the end) is not masked.
- **Names in the draft aren't checked.** The reviewer's code check looks for numbers and email
  addresses only (a reply's own sign-off would read as a name). The agents can't write the
  claimant's name: it is masked in the message and no longer in the summary.
- **A name after "name is" isn't always a person's**: "the landlord's name is Clarion Housing" is
  masked too.
- **It leans towards masking too much.** A date written 12-01-26 reads as a sort code, and any
  8-digit number as an account number. Dates written 2026-12-01 or 01/12/2026, and money amounts,
  are left alone (tested).
- **Drafts made before this change** were made without it; only new messages are masked.

## How to test

Automated (no API key):

```bash
python -m pytest -q tests/test_redact.py      # 52 tests: patterns, names, server, graph, reviewer check
python -m pytest -q                           # everything
```

By hand, with the app running (about $0.20–0.40 for the message):

1. Send a message with identifiers in it:
   ```bash
   curl -s -X POST localhost:8000/messages -H 'content-type: application/json' \
        -d '{"claimant_id": 1, "body": "My name is Alex Marlow, NI number QQ 12 34 56 C, mobile 07700 900123. Why did my payment go up in November?"}'
   ```
2. After 30–60 seconds, open the message in the queue.
   - **Message** at the top: the original text, with the NI and phone numbers (the journal keeps them).
   - **Issues**: any quoted text shows `[name removed]`, `[NI number removed]`, `[phone number removed]`, never the originals.
   - **Draft reply**: no NI or phone number; the checklist has a passed "no personal identifiers" line.
3. See exactly what the agents read (the graph state's `message_text` is the masked text). In the
   container, change 9 to the message ID:
   ```bash
   podman exec uc-journal-assistant_app_1 python -c "
   import asyncio
   from orchestrator.runner import Runner
   async def main():
       r = Runner()
       async with r._graph() as g:
           print((await g.aget_state(r._config(9))).values.get('message_text'))
   asyncio.run(main())"
   ```
   Or try any text for free, without sending a message:
   ```bash
   podman exec uc-journal-assistant_app_1 python -c "
   from mcp_server.redact import redact; print(redact('My name is Bla Bla, NI QQ123456C', names=['Alex Marlow']))"
   ```
4. Check nothing else kept them (on the host; in the container, run the same inside `app`):
   ```bash
   sqlite3 data/ucj.db "select quoted_span from issues order by id desc limit 3"
   sqlite3 data/ucj.db "select count(*) from audit_log where reason like '%QQ%'"   # 0
   ```
