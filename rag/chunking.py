"""Split a guidance page into chunks for search (DAY3-IMPLEMENTATION.md section 1).

1. Read the front matter (title, source URL, dates) and remove it.
2. Split the body at level 2 headings. Text before the first one is an introduction section,
   named after the page title.
3. A section over `max_words` is split at its level 3 headings, then between paragraphs.
4. A piece under `min_words` is joined to the next piece of the same page (or to the previous one
   if it is the last), as long as the result stays within `max_words`.
5. A table is never split: it is one paragraph, and a paragraph is never cut.
6. Every chunk's text starts with the page title and the section heading, so it makes sense alone.

Chunk IDs are the file name and position ("uc-what-youll-get#3"): they stay the same as long as
the file and these settings don't change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

MIN_WORDS = 80
MAX_WORDS = 400

_LINK = re.compile(r"\[([^\]]+)\]\((?:[^()]|\([^)]*\))*\)")   # [text](url) -> text
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")


@dataclass(frozen=True)
class PageMeta:
    doc: str              # file name without .md
    title: str
    source_url: str
    source_updated: str
    retrieved: str


@dataclass(frozen=True)
class Chunk:
    id: str               # "health-what-you-could-get#3"
    doc: str
    title: str
    section: str          # heading path, e.g. "How much you’ll get for housing > If you’re under 35 and live alone"
    source_url: str
    text: str             # starts with title and section heading

    def metadata(self) -> dict:
        return {"doc": self.doc, "title": self.title, "section": self.section, "source_url": self.source_url}


def words(text: str) -> int:
    return len(re.findall(r"\w[\w’'£.,%-]*", text))


def read_page(path: str | Path) -> tuple[PageMeta, str]:
    """Splits front matter from body."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    body = text
    if text.startswith("---\n"):
        end = text.index("\n---", 4)
        for line in text[4:end].splitlines():
            key, sep, value = line.partition(":")
            if sep:
                meta[key.strip()] = value.strip().strip('"').strip("'")
        body = text[end + 4:].lstrip("\n")
    if "title" not in meta or "source_url" not in meta:
        raise ValueError(f"{path.name}: front matter needs title and source_url")
    return PageMeta(doc=path.stem, title=meta["title"], source_url=meta["source_url"],
                    source_updated=meta.get("source_updated", ""), retrieved=meta.get("retrieved", "")), body


@dataclass
class _Piece:
    section: str
    paras: list[str]

    @property
    def n(self) -> int:
        return sum(words(p) for p in self.paras)


def _paragraphs(lines: list[str]) -> list[str]:
    """Blank-line separated blocks. Table rows have no blank lines between them, so a table is
    always one block; a heading line becomes its own block."""
    blocks, cur = [], []
    for line in lines:
        if not line.strip():
            if cur:
                blocks.append("\n".join(cur))
                cur = []
        elif _HEADING.match(line):
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            blocks.append(line)
        else:
            cur.append(line.rstrip())
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _clean(block: str) -> str:
    m = _HEADING.match(block)
    if m:  # headings inside a chunk keep their words, without the #s
        return m.group(2)
    return _LINK.sub(r"\1", block)


def _sections(title: str, body: str) -> list[tuple[str, list[str]]]:
    """[(h2 heading, lines)], with the introduction under the page title. The h1 is dropped."""
    out: list[tuple[str, list[str]]] = [(title, [])]
    for line in body.splitlines():
        m = _HEADING.match(line)
        if m and len(m.group(1)) == 1:
            continue
        if m and len(m.group(1)) == 2:
            out.append((m.group(2), []))
        else:
            out[-1][1].append(line)
    return [(h, lines) for h, lines in out if any(l.strip() for l in lines)]


def _split_section(heading: str, lines: list[str], max_words: int) -> list[_Piece]:
    paras = _paragraphs(lines)
    whole = _Piece(heading, [_clean(p) for p in paras])
    if whole.n <= max_words:
        return [whole]
    # at level 3 headings
    groups: list[_Piece] = [_Piece(heading, [])]
    for p in paras:
        m = _HEADING.match(p)
        if m and len(m.group(1)) == 3:
            groups.append(_Piece(f"{heading} > {m.group(2)}", [m.group(2)]))
        else:
            groups[-1].paras.append(_clean(p))
    groups = [g for g in groups if g.paras]
    # then between paragraphs
    out: list[_Piece] = []
    for g in groups:
        if g.n <= max_words:
            out.append(g)
            continue
        cur = _Piece(g.section, [])
        for p in g.paras:
            if cur.paras and cur.n + words(p) > max_words:
                out.append(cur)
                cur = _Piece(g.section, [])
            cur.paras.append(p)
        if cur.paras:
            out.append(cur)
    return out


def _merge_small(pieces: list[_Piece], min_words: int, max_words: int) -> list[_Piece]:
    out = list(pieces)
    i = 0
    while i < len(out):
        p = out[i]
        if p.n < min_words and len(out) > 1:
            if i + 1 < len(out) and p.n + out[i + 1].n <= max_words:
                nxt = out[i + 1]
                out[i + 1] = _Piece(_join_sections(p.section, nxt.section), [_head(p)] + p.paras + [_head(nxt)] + nxt.paras
                                    if p.section != nxt.section else p.paras + nxt.paras)
                del out[i]
                continue
            if i == len(out) - 1 and i > 0 and out[i - 1].n + p.n <= max_words:
                prev = out[i - 1]
                out[i - 1] = _Piece(_join_sections(prev.section, p.section),
                                    prev.paras + ([_head(p)] if p.section != prev.section else []) + p.paras)
                del out[i]
                continue
        i += 1
    return out


def _head(p: _Piece) -> str:
    return p.section.split(" > ")[-1]


def _join_sections(a: str, b: str) -> str:
    return a if a == b else f"{a}; {b}"


def chunk_page(meta: PageMeta, body: str, min_words: int = MIN_WORDS, max_words: int = MAX_WORDS) -> list[Chunk]:
    """Split at ##, then ###, then paragraphs; never split a table."""
    pieces: list[_Piece] = []
    for heading, lines in _sections(meta.title, body):
        pieces.extend(_split_section(heading, lines, max_words))
    pieces = _merge_small(pieces, min_words, max_words)
    chunks = []
    for n, p in enumerate(pieces, start=1):
        paras = [x for x in p.paras if x.strip() and x.strip() != _head(p)] if p.paras and p.paras[0] == _head(p) else p.paras
        text = f"{meta.title}\n{p.section}\n\n" + "\n\n".join(x for x in paras if x.strip())
        chunks.append(Chunk(id=f"{meta.doc}#{n}", doc=meta.doc, title=meta.title, section=p.section,
                            source_url=meta.source_url, text=text))
    return chunks


def chunk_dir(guidance_dir: str | Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(Path(guidance_dir).glob("*.md")):
        chunks.extend(chunk_page(*read_page(path)))
    return chunks


if __name__ == "__main__":
    import sys

    from config.settings import PROJECT_ROOT

    for c in chunk_dir(sys.argv[1] if len(sys.argv) > 1 else PROJECT_ROOT / "data" / "guidance"):
        print(f"{c.id:34} {words(c.text):4}  {c.section[:80]}")
