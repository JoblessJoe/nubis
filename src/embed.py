import os
import threading
import torch
from sentence_transformers import CrossEncoder, SentenceTransformer
from src.config import log

# Cap CPU threads: torch defaults to every core, and an all-core AVX-512 load
# powered the server off once (2026-11-01). The GPU does the real work.
torch.set_num_threads(int(os.getenv("TORCH_THREADS", "4")))

MODEL = os.getenv("EMBEDDING_MODEL", "paraphrase-multilingual-mpnet-base-v2")
BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))
# Small multilingual cross-encoder (~120M params): leaves VRAM for the OCR model. Empty disables reranking.
RERANK_MODEL = os.getenv("RERANK_MODEL", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1")
_model = None
_reranker = None
_lock = threading.Lock()


def _device() -> str:
    return os.getenv("EMBEDDING_DEVICE") or ("cuda" if torch.cuda.is_available() else "cpu")


def embed(texts: list[str]) -> list[list[float]]:
    global _model
    with _lock:  # scans and searches run in different threads; load the model once
        if _model is None:
            _model = SentenceTransformer(MODEL, device=_device())
            log(f"Embedding model {MODEL} loaded on {_device()}")
    return _model.encode(texts, batch_size=BATCH_SIZE).tolist()


def rerank(query: str, texts: list[str]) -> list[float]:
    """Relevance score per text; all zeros (keeps the given order) when reranking is off."""
    global _reranker
    if not RERANK_MODEL or not texts:
        return [0.0] * len(texts)
    with _lock:
        if _reranker is None:
            _reranker = CrossEncoder(RERANK_MODEL, device=_device())
            log(f"Rerank model {RERANK_MODEL} loaded on {_device()}")
    return _reranker.predict([(query, t) for t in texts], batch_size=BATCH_SIZE).tolist()
