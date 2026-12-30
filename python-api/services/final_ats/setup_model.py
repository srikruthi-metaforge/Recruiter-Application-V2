"""Run once in a new deployment to install the pinned local embedding model."""
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

BASE = "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/"
DEST = Path(__file__).resolve().parent / "models" / "minilm"
ASSETS = {
    "onnx/model.onnx": "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452",
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
}

if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    for name, digest in ASSETS.items():
        file = DEST / Path(name).name
        if file.exists() and sha256(file.read_bytes()).hexdigest() == digest:
            continue
        with urlopen(BASE + name, timeout=120) as response:
            data = response.read()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected asset content for {name}")
        tmp = file.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(file)
    print("Verified local MiniLM model and tokenizer.")
