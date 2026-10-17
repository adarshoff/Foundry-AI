"""Download a benchmark's public image data into the gitignored cache.

MVTec AD is licensed CC BY-NC-SA 4.0 (non-commercial). The official per-category links on mvtec.com returned
HTTP 404 on 2026-10-17; this script uses a Hugging Face mirror of the ORIGINAL archive whose size matches the
official listing, and verifies the SHA-256 recorded on first download.

Run:  python scripts/fetch_benchmark_data.py capsule
"""

from __future__ import annotations

import hashlib
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "benchmarks" / "_cache"

SOURCES = {
    "capsule": {
        "url": "https://huggingface.co/datasets/alexsu52/mvtec_capsule/resolve/main/capsule.tar.xz",
        "size": 404252480,
        "sha256": "f6a41cb11f1589d552888fe9c43a1adcbcae15b70073e19093322f836d00a2b6",
    },
}


def fetch(category: str) -> Path:
    src = SOURCES[category]
    archive = CACHE / "downloads" / f"{category}.tar.xz"
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists() or archive.stat().st_size != src["size"]:
        print("downloading", src["url"])
        urllib.request.urlretrieve(src["url"], archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != src["sha256"]:
        raise SystemExit(f"SHA-256 mismatch for {archive}: {digest}")
    target = CACHE / "mvtec"
    if not (target / category / "train").exists():
        with tarfile.open(archive) as tf:
            tf.extractall(target, filter="data")
    return target / category


if __name__ == "__main__":
    print(fetch(sys.argv[1] if len(sys.argv) > 1 else "capsule"))
