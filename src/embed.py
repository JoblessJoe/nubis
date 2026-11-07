import os
import threading
import torch
from sentence_transformers import SentenceTransformer
from src.config import log

# Cap CPU threads: torch defaults to every core, and an all-core AVX-512 load
# powered the server off once (2026-11-01). The GPU does the real work.
torch.set_num_threads(int(os.getenv("TORCH_THREADS", "4")))

MODEL = os.getenv("EMBEDDING_MODEL", "paraphrase-multilingual-mpnet-base-v2")
BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))
_model = None
_lock = threading.Lock()


def embed(texts: list[str]) -> list[list[float]]:
    global _model
    with _lock:  # scans and searches run in different threads; load the model once
        if _model is None:
            device = os.getenv("EMBEDDING_DEVICE") or ("cuda" if torch.cuda.is_available() else "cpu")
            _model = SentenceTransformer(MODEL, device=device)
            log(f"Embedding model {MODEL} loaded on {device}")
    return _model.encode(texts, batch_size=BATCH_SIZE).tolist()
