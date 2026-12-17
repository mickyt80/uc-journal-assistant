"""all-MiniLM-L6-v2 embeddings, run locally with ONNX Runtime (no cost, no network once downloaded).

This is the same model and the same files as Chroma's built-in default embedder. Chroma's own
loader doesn't work with tokenizers 1.0 (it calls `enable_truncation`, which 1.0 removed), so this
loads the files itself: tokenise (at most 256 tokens), run the model, average the token vectors,
normalise to length 1.

The model files are downloaded once by Chroma's downloader into ~/.cache/chroma/onnx_models/
(about 80 MB), or read from UCJ_EMBED_MODEL_DIR if set (the Docker image does this on day 5).
"""

from __future__ import annotations

import os
from functools import cached_property
from pathlib import Path

import numpy as np
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings

MODEL_NAME = "all-MiniLM-L6-v2"
MAX_TOKENS = 256
BATCH = 32


def model_dir() -> Path:
    env = os.getenv("UCJ_EMBED_MODEL_DIR")
    if env:
        return Path(env)
    from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import ONNXMiniLM_L6_V2

    downloader = ONNXMiniLM_L6_V2()
    path = Path(downloader.DOWNLOAD_PATH) / downloader.EXTRACTED_FOLDER_NAME
    if not (path / "model.onnx").exists():
        downloader._download_model_if_not_exists()  # Chroma's own download and checksum
    return path


class MiniLM(EmbeddingFunction[Documents]):
    def __init__(self, path: str | Path | None = None):
        self._path = Path(path) if path else None

    @staticmethod
    def name() -> str:
        return "ucj-minilm-onnx"

    def get_config(self) -> dict:
        return {}

    @staticmethod
    def build_from_config(config: dict) -> "MiniLM":
        return MiniLM()

    def is_legacy(self) -> bool:
        return False

    @cached_property
    def _parts(self):
        import onnxruntime as ort
        import tokenizers

        path = self._path or model_dir()
        tok = tokenizers.Tokenizer.from_file(str(path / "tokenizer.json"))
        tok.truncation = tokenizers.Truncation(max_length=MAX_TOKENS)
        tok.padding = tokenizers.Padding()  # pad to the longest text in the batch
        so = ort.SessionOptions()
        so.log_severity_level = 3
        session = ort.InferenceSession(str(path / "model.onnx"), so, providers=["CPUExecutionProvider"])
        return tok.compile(), session

    def __call__(self, input: Documents) -> Embeddings:
        tok, session = self._parts
        out: list[np.ndarray] = []
        for i in range(0, len(input), BATCH):
            enc = tok.encode_batch(list(input[i:i + BATCH]))
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            hidden = session.run(None, {"input_ids": ids, "attention_mask": mask,
                                        "token_type_ids": np.zeros_like(ids)})[0]
            m = mask[..., None].astype(np.float32)
            pooled = (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
            pooled /= np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12, None)
            out.extend(pooled.astype(np.float32))
        return out
