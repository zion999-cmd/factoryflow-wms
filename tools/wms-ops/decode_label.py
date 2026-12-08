"""Decode a generated Code 128 label back to its text (P0006.2 label acceptance).

The encoder is `python-barcode`; the decoder here is `zxing-cpp`, a standard reader. Using a
*reader we did not write* is the point: it proves a printed Designer label scans back to the same
location code, rather than asserting our own encoder against itself.

    backend/.venv/bin/python tools/wms-ops/decode_label.py A01-R01-L1-S1
"""
from __future__ import annotations

import io
import sys

import barcode
import zxingcpp
from barcode.writer import ImageWriter
from PIL import Image


def decode(code: str) -> str:
    buffer = io.BytesIO()
    barcode.Code128(code, writer=ImageWriter()).write(buffer)
    buffer.seek(0)
    results = zxingcpp.read_barcodes(Image.open(buffer))
    if not results:
        raise SystemExit("no barcode could be decoded")
    return results[0].text


if __name__ == "__main__":
    print(decode(sys.argv[1] if len(sys.argv) > 1 else "DEMO-0001"))
