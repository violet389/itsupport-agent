"""Verified CSV reader for Pereira's IT tickets (Zenodo 7648117, v2)."""

import csv
import hashlib
import io
import urllib.request
from pathlib import Path

URL = "https://zenodo.org/records/7648117/files/"
SHA256 = {
    "X_train.csv": "789712f97fb472544eeb82d8f5a142ed46e0bf254c6c34ac53a9f1575a9d460e",
    "y_train.csv": "cb851ff4d5e792886504b3040bcc85a5dbf94514d31293eddd6d69fcb7278d53",
    "X_test.csv": "4b808bc32c57f063960a3a4e7a4a30769c96be8143649aadc86835f4cb9763e5",
    "y_test.csv": "2b10db5e2f071e649efb3d40dd007ec62bc661f35b4afaf44117a00865760f94",
}


def checked(name, data):
    if hashlib.sha256(data).hexdigest() != SHA256[name]:
        raise ValueError(f"Unexpected SHA-256 for {name}")
    return data


def download(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    for name in SHA256:
        path = directory / name
        if path.exists():
            checked(name, path.read_bytes())
            continue
        with urllib.request.urlopen(URL + name + "?download=1", timeout=45) as response:
            data = checked(name, response.read(2_000_000))
        with path.open("xb") as stream:
            stream.write(data)


def column(directory, name, key):
    data = checked(name, (directory / name).read_bytes())
    rows = {}
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")):
        if not row["id"] or row["id"] in rows:
            raise ValueError("Missing or duplicate ticket ID")
        rows[row["id"]] = row[key]
    return rows


def load(directory, split):
    if split not in {"train", "test"}:
        raise ValueError("Unknown split")
    texts = column(directory, f"X_{split}.csv", "text")
    labels = column(directory, f"y_{split}.csv", "category_truth")
    if texts.keys() != labels.keys():
        raise ValueError("Unmatched ticket IDs")
    return [(i, text, labels[i]) for i, text in texts.items()]
