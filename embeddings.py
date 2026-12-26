"""Pinned local Indic-E5 encoder. Downloads happen only during explicit setup."""

import hashlib
import os
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / ".models"
REV = "ffd733c5a6bf7176ac423d683da51a1fae3462a8"
FILES = {
    "tokenizer.json": "a5934fca59a09169269b44df5fd61e6c6d6a219527c0355fa94fd34034aff432",
    "onnx/model_quantized.onnx": "d7bf1db6daf3fb3d14710cc6aff8e4746b748223b481aa59bac52138888783b1",
}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch():
    MODEL.mkdir(exist_ok=True)
    for remote, expected in FILES.items():
        dest = MODEL / Path(remote).name
        if dest.is_file() and digest(dest) == expected:
            continue
        part = dest.with_suffix(".part")
        url = f"https://huggingface.co/cidcodes/indic-e5-small/resolve/{REV}/{remote}"
        with urlopen(url, timeout=90) as src, part.open("wb") as out:
            while chunk := src.read(1024 * 256):
                out.write(chunk)
        if digest(part) != expected:
            raise ValueError(f"Unexpected file digest for {remote}")
        part.replace(dest)


class Encoder:
    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        for name, sha in FILES.items():
            if digest(MODEL / Path(name).name) != sha:
                raise ValueError(f"Invalid model artifact {name}")
        # The pinned tokenizer includes right padding and 128-token truncation.
        self.tok = Tokenizer.from_file(str(MODEL / "tokenizer.json")).compile()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(
            str(MODEL / "model_quantized.onnx"),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )

    def encode(self, texts):
        import numpy as np

        tokens = self.tok.encode_batch(texts)
        arrays = {
            key: np.asarray([getattr(t, attr) for t in tokens], dtype=np.int64)
            for key, attr in [
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            ]
        }
        hidden = self.session.run(None, arrays)[0]
        mask = arrays["attention_mask"][..., None].astype(np.float32)
        pooled = (hidden * mask).sum(axis=1) / mask.sum(axis=1)
        return pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9)


def enabled():
    return (
        os.getenv("TWIGGY_EMBEDDINGS", "auto") != "off"
        and (MODEL / "vectors.npz").exists()
    )


if __name__ == "__main__":
    import numpy as np

    from retrieval import DOCS, signature

    fetch()
    encoder = Encoder()
    vectors = np.vstack(
        [
            encoder.encode(["passage: " + x for x in DOCS[i : i + 8]])
            for i in range(0, len(DOCS), 8)
        ]
    )
    if vectors.shape != (len(DOCS), 384) or not np.isfinite(vectors).all():
        raise ValueError("Invalid passage vectors")
    np.savez(MODEL / "vectors.npz", vectors=vectors, signature=signature())
    print("Indexed", vectors.shape)
