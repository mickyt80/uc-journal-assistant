"""Build the guidance collection from scratch (DAY3-IMPLEMENTATION.md section 2).

    python -m rag.ingest

Deletes the `uc_guidance` collection, chunks every file in data/guidance/, embeds the chunks with
all-MiniLM-L6-v2 (local) and stores them in Chroma in rag/chroma_store/. Running it again gives
the same collection.
"""

from __future__ import annotations

import sys
from pathlib import Path

from config.settings import PROJECT_ROOT
from rag.chunking import chunk_dir

GUIDANCE_DIR = PROJECT_ROOT / "data" / "guidance"
STORE_DIR = PROJECT_ROOT / "rag" / "chroma_store"
COLLECTION = "uc_guidance"


def client(store_dir: str | Path = STORE_DIR):
    import chromadb
    from chromadb.config import Settings

    return chromadb.PersistentClient(path=str(store_dir), settings=Settings(anonymized_telemetry=False))


def ingest(guidance_dir: str | Path = GUIDANCE_DIR, store_dir: str | Path = STORE_DIR,
           collection: str = COLLECTION) -> int:
    """Deletes and rebuilds the collection. Returns the number of chunks."""
    from rag.embedding import MiniLM

    chunks = chunk_dir(guidance_dir)
    if not chunks:
        raise ValueError(f"no guidance pages in {guidance_dir}")
    db = client(store_dir)
    try:
        db.delete_collection(collection)
    except Exception:  # noqa: BLE001  not there yet
        pass
    col = db.create_collection(collection, embedding_function=MiniLM(), metadata={"hnsw:space": "cosine"})
    col.add(ids=[c.id for c in chunks], documents=[c.text for c in chunks],
            metadatas=[c.metadata() for c in chunks])
    return len(chunks)


if __name__ == "__main__":
    n = ingest(*sys.argv[1:2])
    pages = len(list(Path(sys.argv[1] if len(sys.argv) > 1 else GUIDANCE_DIR).glob("*.md")))
    print(f"Ingested {pages} pages as {n} chunks into '{COLLECTION}' in {STORE_DIR.relative_to(PROJECT_ROOT)}/")
