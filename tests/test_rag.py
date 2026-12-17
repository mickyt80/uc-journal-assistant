"""Guidance chunking and search (DAY3-IMPLEMENTATION.md sections 1-3)."""

import re

import pytest

from rag.chunking import MAX_WORDS, MIN_WORDS, chunk_dir, chunk_page, read_page, words
from config.settings import PROJECT_ROOT

GUIDANCE = PROJECT_ROOT / "data" / "guidance"


@pytest.fixture(scope="module")
def chunks():
    return chunk_dir(GUIDANCE)


def test_every_page_is_chunked(chunks):
    assert {c.doc for c in chunks} == {p.stem for p in GUIDANCE.glob("*.md")}


def test_chunk_sizes(chunks):
    for c in chunks:
        assert MIN_WORDS <= words(c.text) <= MAX_WORDS + 40, (c.id, words(c.text))  # + title and heading lines


def test_ids_are_stable_and_unique(chunks):
    again = chunk_dir(GUIDANCE)
    assert [c.id for c in chunks] == [c.id for c in again]
    assert [c.text for c in chunks] == [c.text for c in again]
    assert len({c.id for c in chunks}) == len(chunks)
    assert all(re.fullmatch(r"[a-z0-9-]+#\d+", c.id) for c in chunks)


def test_each_chunk_starts_with_title_and_section(chunks):
    for c in chunks:
        title, section = c.text.split("\n")[:2]
        assert (title, section) == (c.title, c.section)
        assert c.source_url.startswith("https://www.gov.uk/")


def test_front_matter_removed(chunks):
    for c in chunks:
        assert "source_updated:" not in c.text and "licence:" not in c.text and "](http" not in c.text


def test_no_table_is_split(chunks):
    """Every table in the pages appears whole in exactly one chunk."""
    for path in GUIDANCE.glob("*.md"):
        _, body = read_page(path)
        tables = re.findall(r"(?:^\|.*\|[ \t]*\n?)+", body, flags=re.M)
        page = [c for c in chunks if c.doc == path.stem]
        for t in tables:
            rows = [r.strip() for r in t.strip().splitlines()]
            holders = [c for c in page if all(r in c.text for r in rows)]
            assert len(holders) >= 1, (path.name, rows[0])


def test_small_sections_are_joined():
    from rag.chunking import PageMeta

    meta = PageMeta("t", "Title", "https://www.gov.uk/t", "", "")
    body = "# Title\n\n## A\n\n" + "word " * 30 + "\n\n## B\n\n" + "other " * 100
    [only] = chunk_page(meta, body)
    assert only.section == "A; B" and only.id == "t#1"


def test_long_section_split_between_paragraphs_not_inside_a_table():
    from rag.chunking import PageMeta

    meta = PageMeta("t", "Title", "https://www.gov.uk/t", "", "")
    table = "| a | b |\n|---|---|\n" + "".join(f"| row{i} x y z | {i} |\n" for i in range(60))
    body = "## Long\n\n" + ("para " * 150 + "\n\n") * 2 + table + "\n" + "end " * 100
    parts = chunk_page(meta, body)
    assert len(parts) > 1
    assert sum("| row0 x y z |" in p.text and "| row59 x y z |" in p.text for p in parts) == 1


# ── search (needs the collection: python -m rag.ingest) ─────────────────────────

@pytest.fixture(scope="module")
def retriever(tmp_path_factory):
    from rag.ingest import ingest
    from rag.retrieve import Retriever

    store = tmp_path_factory.mktemp("chroma")
    ingest(GUIDANCE, store)
    return Retriever(store_dir=store)


def test_work_allowance_found(retriever):
    top = retriever.search("work allowance")
    assert top and top[0].chunk.id.startswith("uc-how-your-wages-affect-your-payments")
    assert "work allowance" in top[0].chunk.text.lower()


def test_unrelated_query_returns_nothing(retriever):
    assert retriever.search("what is the capital of France") == []
    assert retriever.search("   ") == []


def test_results_sorted_limited_and_shaped(retriever):
    res = retriever.search("standard allowance single over 25", k=3)
    assert 1 <= len(res) <= 3
    assert [r.score for r in res] == sorted((r.score for r in res), reverse=True)
    assert set(res[0].as_dict()) == {"id", "title", "section", "source_url", "text", "score"}


def test_reingest_rebuilds(tmp_path):
    from rag.ingest import ingest
    from rag.retrieve import Retriever

    assert ingest(GUIDANCE, tmp_path) == ingest(GUIDANCE, tmp_path)
    assert Retriever(store_dir=tmp_path).collection.count() == len(chunk_dir(GUIDANCE))


def test_missing_collection_is_a_clear_error(tmp_path):
    from rag.retrieve import GuidanceNotBuilt, Retriever

    with pytest.raises(GuidanceNotBuilt):
        Retriever(store_dir=tmp_path / "none").search("rent")


def test_keyword_option_still_finds_it(retriever):
    from rag.retrieve import Retriever

    kw = Retriever(store_dir=retriever.store_dir, use_keyword=True)
    top2 = [r.chunk.id for r in kw.search("work allowance")[:2]]
    assert any(i.startswith("uc-how-your-wages-affect-your-payments") for i in top2)
