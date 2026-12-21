"""Personal identifiers: found by pattern, masked before any agent reads a message.

`redact(text, names)` replaces NI numbers, card numbers, sort codes, bank account numbers, phone
numbers and email addresses with a placeholder such as "[NI number removed]", and names with
"[name removed]": the claimant's own name from the record (in full, or the first or last name on its
own), and words written after "my name is", "I'm called" and the like, or as a sign-off ("Thanks,
Alex"). `masked_message` looks the name up and is what both the MCP server (`read_message`) and the
graph (triage's quote check) use, so they always agree; no agent (and so no model) sees what was
masked, and the journal keeps the original for the case manager. `find_identifiers(text)` finds the
numbers and email addresses, for the reviewer's check on the draft.

Public contact details that appear in the guidance pages (the Universal Credit helpline, DWP email
addresses) are not personal: they are left alone in messages and allowed in drafts.

Patterns, not understanding: other people's names written any other way ("my partner Sam moved
in"), addresses and other free-text details are not caught (see docs/privacy-notes.md). They lean
towards masking too much: a date written 12-01-26 reads as a sort code, and any 8-digit number as an
account number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

GUIDANCE_DIR = Path(__file__).resolve().parent.parent / "data" / "guidance"

# Order matters: longer or more specific numbers first, so a card number isn't read as a phone
# number plus an account number.
PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    ("email address", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    # Two letters, six digits, a letter A-D; spaces allowed. Broader than the official rules on
    # purpose: example numbers such as QQ 12 34 56 C must be masked too.
    ("NI number", re.compile(r"\b[A-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b", re.IGNORECASE)),
    ("card number", re.compile(r"\b\d(?:[ -]?\d){12,18}\b")),
    ("sort code", re.compile(r"\b\d{2}[- ]\d{2}[- ]\d{2}\b|(?<=sort code )\d{6}\b|(?<=sort code: )\d{6}\b",
                              re.IGNORECASE)),
    ("phone number", re.compile(r"(?:\+44\s?(?:\(0\)\s?)?|\b0)\d(?:[ -]?\d){8,9}\b")),
    ("account number", re.compile(r"\b\d{8}\b")),
)


NAME = "name"

# Words that end a name after "my name is" (people often write names in lower case, so the words
# themselves can't be told apart by case): "my name is on the tenancy" masks nothing.
_STOP = ("a", "an", "and", "also", "as", "at", "because", "but", "by", "for", "from", "how", "i", "im",
         "in", "is", "it", "its", "my", "not", "of", "on", "or", "please", "so", "still", "that", "the",
         "this", "to", "was", "what", "when", "why", "with")
_WORD = r"[A-Za-z][A-Za-z'’-]*\b"
_FREE = rf"(?!(?:{'|'.join(_STOP)})\b){_WORD}"            # a word that isn't a stop word
_CAP = r"[A-Z][A-Za-z'’-]*\b"                              # a capitalised word
# "my name is Bla Bla", "my partner's name is Sam Jones", "I'm called Jo", "name: Kit Varley"
INTRO = re.compile(rf"(?i:(?<![A-Za-z])(?:name is|name's|names is|i am called|i'm called|im called|name:)\s+)"
                   rf"((?i:{_FREE})(?:\s+(?i:{_FREE})){{0,2}})")
# "Thanks, Alex" / "Kind regards\nAlex Marlow" at the end of a line or of the message
SIGNOFF = re.compile(rf"(?i:(?<![A-Za-z])(?:kind regards|best regards|regards|best wishes|many thanks|"
                     rf"thanks|thank you|cheers|yours sincerely|yours faithfully|sincerely)[,.!]?[ \t]*\n?[ \t]*)"
                     rf"({_CAP}(?:[ \t]+{_CAP}){{0,2}})(?=[ \t]*[.!]?[ \t]*(?:\n|$))")


def placeholder(kind: str) -> str:
    return f"[{kind} removed]"


def _key(kind: str, value: str) -> str:
    """Comparable form: digits only for numbers, lower case for emails."""
    return value.strip().lower() if kind == "email address" else re.sub(r"\D", "", value)


@lru_cache(maxsize=1)
def public_contacts() -> frozenset[tuple[str, str]]:
    """(kind, key) of every phone number and email address in the guidance pages."""
    found: set[tuple[str, str]] = set()
    for page in sorted(GUIDANCE_DIR.glob("*.md")):
        text = page.read_text(encoding="utf-8")
        for kind, pattern in PATTERNS:
            if kind in ("phone number", "email address"):
                found.update((kind, _key(kind, m.group(0))) for m in pattern.finditer(text))
    return frozenset(found)


def _is_public(kind: str, value: str) -> bool:
    return (kind, _key(kind, value)) in public_contacts()


@dataclass
class Redacted:
    text: str
    removed: dict[str, int] = field(default_factory=dict)   # kind -> how many


def _mask_names(text: str, names: list[str], find_names: bool, removed: dict[str, int]) -> str:
    def count(n: int) -> None:
        if n:
            removed[NAME] = removed.get(NAME, 0) + n

    for full in names:   # the record's name: in full (any case), then each part as a capitalised word
        parts = [p for p in full.split() if len(p) >= 2]
        text, n = re.subn(rf"(?<![A-Za-z]){re.escape(full)}(?![A-Za-z])", placeholder(NAME), text,
                          flags=re.IGNORECASE)
        count(n)
        for part in parts:
            text, n = re.subn(rf"(?<![A-Za-z]){re.escape(part)}(?![A-Za-z])", placeholder(NAME), text)
            count(n)
    for pattern in ((INTRO, SIGNOFF) if find_names else ()):   # names introduced or signed with
        def swap(m: re.Match) -> str:
            count(1)
            return m.group(0)[:m.start(1) - m.start(0)] + placeholder(NAME)
        text = pattern.sub(swap, text)
    return text


def redact(text: str, names: list[str] | tuple[str, ...] = (), find_names: bool = True) -> Redacted:
    """The text with every personal identifier replaced by a placeholder, and what was removed.
    `names`: names to mask wherever they appear (the claimant's own, from the record).
    `find_names`: also mask names after "my name is" and the like, and in a sign-off."""
    removed: dict[str, int] = {}
    for kind, pattern in PATTERNS:
        def swap(m: re.Match, kind=kind) -> str:
            if _is_public(kind, m.group(0)):
                return m.group(0)
            removed[kind] = removed.get(kind, 0) + 1
            return placeholder(kind)
        text = pattern.sub(swap, text)
    text = _mask_names(text, list(names), find_names, removed)
    return Redacted(text, removed)


def masked_message(conn, body: str, claimant_id: int) -> Redacted:
    """A journal message as the agents see it: identifiers masked, and the claimant's own name too."""
    row = conn.execute("SELECT name FROM claimants WHERE id = ?", (claimant_id,)).fetchone()
    return redact(body, names=[row[0]] if row and row[0] else [])


def find_identifiers(text: str) -> list[str]:
    """The kinds of personal identifier (numbers, email addresses) in the text; public contact
    details don't count. Names aren't looked for: a reply's own sign-off would read as one."""
    return [k for k in redact(text, find_names=False).removed if k != NAME]
