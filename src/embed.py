import gc
import os
import threading
import time
import torch
from sentence_transformers import CrossEncoder, SentenceTransformer
from src.config import log


MODEL = os.getenv("EMBEDDING_MODEL", "paraphrase-multilingual-mpnet-base-v2")
BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))
# Small multilingual cross-encoder (~120M params): leaves VRAM for the OCR model. Empty disables reranking.
RERANK_MODEL = os.getenv("RERANK_MODEL", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1")
# Free the GPU after this many idle seconds so a big LLM can use the card. 0 keeps models loaded.
IDLE_UNLOAD_S = int(os.getenv("EMBEDDING_IDLE_UNLOAD_S", "300"))
_model = None
_reranker = None
_lock = threading.Lock()
_last_used = 0.0


def _device() -> str:
    return os.getenv("EMBEDDING_DEVICE") or ("cuda" if torch.cuda.is_available() else "cpu")


def unload_if_idle(now: float | None = None) -> bool:
    """Drop both models once idle long enough; the next call reloads them (~seconds)."""
    global _model, _reranker
    with _lock:
        if _model is None and _reranker is None:
            return False
        if (now or time.monotonic()) - _last_used < IDLE_UNLOAD_S:
            return False
        _model = _reranker = None
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()  # ponytail: the CUDA context (~300 MB) stays; a subprocess would free it too
    log("Embedding/rerank models unloaded (idle)")
    return True


def _watch_idle():
    while True:
        time.sleep(30)
        unload_if_idle()


if IDLE_UNLOAD_S:
    threading.Thread(target=_watch_idle, daemon=True).start()


def embed(texts: list[str]) -> list[list[float]]:
    global _model, _last_used
    with _lock:  # scans and searches run in different threads; load the model once
        _last_used = time.monotonic()
        if _model is None:
            _model = SentenceTransformer(MODEL, device=_device())
            log(f"Embedding model {MODEL} loaded on {_device()}")
        model = _model  # local ref: the idle unloader may clear the global mid-encode
    return model.encode(texts, batch_size=BATCH_SIZE).tolist()


def rerank(query: str, texts: list[str]) -> list[float]:
    """Relevance score per text; all zeros (keeps the given order) when reranking is off."""
    global _reranker, _last_used
    if not RERANK_MODEL or not texts:
        return [0.0] * len(texts)
    with _lock:
        _last_used = time.monotonic()
        if _reranker is None:
            _reranker = CrossEncoder(RERANK_MODEL, device=_device())
            log(f"Rerank model {RERANK_MODEL} loaded on {_device()}")
        reranker = _reranker
    return reranker.predict([(query, t) for t in texts], batch_size=BATCH_SIZE).tolist()
