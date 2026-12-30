"""Local MiniLM inference. No resume text leaves the API process."""
import json
import logging
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np

MODEL = Path(__file__).resolve().parent / "models" / "minilm"
logger = logging.getLogger(__name__)


class MiniLM:
    def __init__(self):
        import onnxruntime as ort
        runtime = str(MODEL / "runtime")
        if (MODEL / "runtime").is_dir() and runtime not in sys.path:
            sys.path.append(runtime)
        from tokenizers import Tokenizer
        config = json.loads((MODEL / "tokenizer.json").read_text(encoding="utf8"))
        # Split long documents ourselves rather than silently truncating at 128 tokens.
        config.update(truncation=None, padding=None)
        tokenizer = Tokenizer.from_str(json.dumps(config))
        self.tokenizer = tokenizer.compile() if hasattr(tokenizer, "compile") else tokenizer
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 3
        self.session = ort.InferenceSession(str(MODEL / "model.onnx"), opts,
                                            providers=["CPUExecutionProvider"])
        self.embed("model health check")

    def embed(self, text):
        tokens = self.tokenizer.encode(text).ids[1:-1]
        return self.embed_tokens(tokens)

    def embed_tokens(self, tokens):
        # Bound CPU and memory; sample across the document for long files.
        starts = list(range(0, max(len(tokens), 1), 224))
        if len(starts) > 16:
            starts = [starts[i] for i in np.linspace(0, len(starts)-1, 16, dtype=int)]
        chunks = [[101, *tokens[i:i+254], 102] for i in starts]
        ids = np.zeros((len(chunks), max(map(len, chunks))), dtype=np.int64)
        for i, chunk in enumerate(chunks):
            ids[i, :len(chunk)] = chunk
        mask = (ids != 0).astype(np.int64)
        hidden = self.session.run(None, {"input_ids": ids, "attention_mask": mask,
                                       "token_type_ids": np.zeros_like(ids)})[0]
        vectors = (hidden * mask[..., None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
        return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)

    def similarity(self, resume, job):
        # Compare each JD passage with the most relevant resume passages.
        scores = self.embed(resume) @ self.embed(job).T
        return float(np.sort(scores, axis=0)[-3:].mean())


@lru_cache(maxsize=1)
def local_model():
    if (MODEL / "model.onnx").is_file():
        try:
            return MiniLM()
        except Exception:
            logger.exception("MiniLM initialization failed. Check model and tokenizer assets.")
    return None
