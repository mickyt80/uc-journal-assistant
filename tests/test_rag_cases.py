"""Checks on eval/rag_cases.jsonl: every label points at a real page and a real heading in it."""

import re
from collections import Counter
from pathlib import Path

import pytest

from eval import build_rag_cases
from eval.models import load_rag_cases

GUIDANCE = Path(__file__).resolve().parent.parent / "data" / "guidance"
CASES = load_rag_cases()
COVERED = [c for c in CASES if c.covered]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'")).strip().lower()


def headings(page: str) -> set[str]:
    text = (GUIDANCE / page).read_text()
    return {_norm(m) for m in re.findall(r"^#{1,6}\s+(.+?)\s*$", text, re.M)}


def test_file_matches_generator():
    assert [c.model_dump() for c in CASES] == [c.model_dump() for c in build_rag_cases.with_chunk_ids(build_rag_cases.CASES)]


def test_about_thirty_covered_and_five_not():
    assert 28 <= len(COVERED) <= 40
    assert len(CASES) - len(COVERED) >= 5


def test_every_guidance_page_has_questions():
    pages = Counter(p for c in COVERED for p in c.expected_pages)
    for page in GUIDANCE.glob("*.md"):
        assert pages[page.name] >= 2, f"{page.name} has fewer than 2 questions"


@pytest.mark.parametrize("c", COVERED, ids=lambda c: c.id)
def test_labels_point_at_real_headings(c):
    assert c.expected_pages, "covered question needs at least one page"
    for page, section in zip(c.expected_pages, c.expected_sections):
        assert (GUIDANCE / page).exists(), f"no page {page}"
        assert _norm(section) in headings(page), f"'{section}' is not a heading in {page}"


@pytest.mark.parametrize("c", [c for c in CASES if not c.covered], ids=lambda c: c.id)
def test_not_covered_questions_have_no_labels_and_no_answer_in_guidance(c):
    assert not c.expected_pages and not c.expected_sections
    topic = re.search(r"(Pension Credit|Child Benefit|State Pension|Winter Fuel|Blue Badge)", c.question).group(1)
    for page in GUIDANCE.glob("*.md"):
        text = page.read_text()
        # the topic may be mentioned in passing, but never with an amount or how to apply/eligibility
        for line in text.splitlines():
            if topic.lower() in line.lower():
                assert not re.search(r"£\d", line), f"{page.name} gives an amount for {topic}"


def test_chunk_ids_filled_in_and_real():
    """Day 3: every covered question names the chunks that hold its answer, and they exist."""
    from rag.chunking import chunk_dir

    chunks = {c.id: c for c in chunk_dir(GUIDANCE)}
    for c in CASES:
        if not c.covered:
            assert c.expected_chunk_ids == []
            continue
        assert c.expected_chunk_ids, c.id
        for cid in c.expected_chunk_ids:
            assert cid in chunks, (c.id, cid)
            assert chunks[cid].doc + ".md" in c.expected_pages, (c.id, cid)
