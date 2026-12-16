"""Pinned optional Chinese BGE encoder. Downloads happen only via an explicit CLI."""

from hashlib import sha256
from pathlib import Path

BASE = "https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/75c43b069aac4d136ba6bc1122f995fedcfd2781/"
FILES = {
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "onnx/model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}


def verify(name, data):
    if sha256(data).hexdigest() != FILES[name]:
        raise ValueError("Invalid BGE checksum: " + name)
    return data


class BGE:
    def __init__(self, folder):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        def read(name):
            return verify(name, (Path(folder) / Path(name).name).read_bytes())

        self.tokenizer = Tokenizer.from_str(read("tokenizer.json").decode())
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        self.model = ort.InferenceSession(
            read("onnx/model_quantized.onnx"), opts, providers=["CPUExecutionProvider"]
        )

    def __call__(self, texts):
        import numpy as np

        batch = self.tokenizer.encode_batch(texts)
        arrays = {
            key: np.asarray([getattr(item, attr) for item in batch], dtype=np.int64)
            for key, attr in [
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            ]
        }
        return self.model.run(["last_hidden_state"], arrays)[0][:, 0, :].copy()


if __name__ == "__main__":
    import argparse
    import urllib.request

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    folder = p.parse_args().folder
    folder.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        with urllib.request.urlopen(BASE + name, timeout=90) as response:
            data = verify(name, response.read())
        (folder / Path(name).name).write_bytes(data)
