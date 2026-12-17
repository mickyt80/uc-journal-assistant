"""Guidance search, used by the MCP server's search_guidance tool.

Score = 1 - cosine distance (1 is identical, 0 unrelated). Results under `min_score` are dropped.
With `use_keyword`, the score is a mix of the vector score and a BM25 keyword score.

Open decision 2 (PLAN.md), settled on day 3 with eval/run_rag.py: vector search alone put an expected
chunk in the top 5 for 27 of 33 questions (82%); with keyword scoring added, 30 of 33 (91%). So the
server uses both (USE_KEYWORD). The minimum score stays low: questions the guidance doesn't cover
score as high as some it does (0.55 against 0.43), so a cut-off can't separate them; the Guidance
agent decides "not covered".
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from rag.chunking import Chunk
from rag.ingest import COLLECTION, STORE_DIR, client

MIN_SCORE = 0.30          # drops only clearly unrelated text
KEYWORD_WEIGHT = 0.3
USE_KEYWORD = True        # the server's setting; see above


@dataclass(frozen=True)
class ScoredChunk:
    chunk: Chunk
    score: float

    def as_dict(self) -> dict:
        c = self.chunk
        return {"id": c.id, "title": c.title, "section": c.section, "source_url": c.source_url,
                "text": c.text, "score": round(self.score, 3)}


class GuidanceNotBuilt(RuntimeError):
    pass


def _terms(text: str) -> list[str]:
    return re.findall(r"[a-z0-9£]+", text.lower())


class Retriever:
    def __init__(self, store_dir: str | Path = STORE_DIR, collection: str = COLLECTION,
                 min_score: float = MIN_SCORE, use_keyword: bool = False):
        self.store_dir, self.collection_name = Path(store_dir), collection
        self.min_score, self.use_keyword = min_score, use_keyword

    @cached_property
    def collection(self):
        from rag.embedding import MiniLM

        try:
            return client(self.store_dir).get_collection(self.collection_name, embedding_function=MiniLM())
        except Exception as e:  # noqa: BLE001
            raise GuidanceNotBuilt("The guidance collection doesn't exist: run `python -m rag.ingest`.") from e

    @cached_property
    def _all(self) -> list[Chunk]:
        got = self.collection.get(include=["documents", "metadatas"])
        return [Chunk(id=i, text=d, **m) for i, d, m in zip(got["ids"], got["documents"], got["metadatas"])]

    @cached_property
    def _bm25(self):
        docs = [_terms(c.text) for c in self._all]
        df = Counter(t for d in docs for t in set(d))
        avg = sum(map(len, docs)) / len(docs)
        return docs, df, avg

    def _keyword_scores(self, query: str) -> dict[str, float]:
        docs, df, avg = self._bm25
        n, k1, b = len(docs), 1.5, 0.75
        raw = {}
        for chunk, d in zip(self._all, docs):
            tf = Counter(d)
            s = sum(math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) * tf[t] * (k1 + 1)
                    / (tf[t] + k1 * (1 - b + b * len(d) / avg)) for t in set(_terms(query)) if t in tf)
            raw[chunk.id] = s
        top = max(raw.values(), default=0) or 1
        return {k: v / top for k, v in raw.items()}

    def search(self, query: str, k: int = 5) -> list[ScoredChunk]:
        if not query or not query.strip():
            return []
        k = max(1, min(int(k), 10))
        n = self.collection.count()
        res = self.collection.query(query_texts=[query], n_results=n if self.use_keyword else min(k, n),
                                    include=["documents", "metadatas", "distances"])
        scored = [ScoredChunk(Chunk(id=i, text=d, **m), 1 - dist)
                  for i, d, m, dist in zip(res["ids"][0], res["documents"][0], res["metadatas"][0],
                                           res["distances"][0])]
        if self.use_keyword:
            kw = self._keyword_scores(query)
            scored = [ScoredChunk(s.chunk, (1 - KEYWORD_WEIGHT) * s.score + KEYWORD_WEIGHT * kw.get(s.chunk.id, 0))
                      for s in scored]
            scored.sort(key=lambda s: s.score, reverse=True)
        return [s for s in scored[:k] if s.score >= self.min_score]


if __name__ == "__main__":
    import sys

    for s in Retriever(use_keyword="--keyword" in sys.argv).search(" ".join(a for a in sys.argv[1:] if a != "--keyword")):
        print(f"{s.score:.3f}  {s.chunk.id:34} {s.chunk.section[:70]}")
