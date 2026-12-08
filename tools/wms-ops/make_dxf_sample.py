"""Write a small, synthetic DXF sample as base64 (P0006.2 CAD acceptance fixture).

Real factory drawings must never be committed, so the sample is generated here: a wall line, a
closed area boundary and a circle, in millimetres on two layers. The Designer's DXF parser is
exercised against a genuine DXF produced by `ezdxf`.

    backend/.venv/bin/python tools/wms-ops/make_dxf_sample.py
"""
from __future__ import annotations

import base64
import io

import ezdxf


def build() -> str:
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4          # millimetres
    model = doc.modelspace()
    model.add_line((0, 0), (20000, 0), dxfattribs={"layer": "WALLS"})
    model.add_lwpolyline(
        [(0, 0), (20000, 0), (20000, 8000), (0, 8000)], close=True,
        dxfattribs={"layer": "AREAS"})
    model.add_circle((10000, 4000), radius=800, dxfattribs={"layer": "AREAS"})
    buffer = io.StringIO()
    doc.write(buffer)
    return base64.b64encode(buffer.getvalue().encode("utf-8")).decode("ascii")


if __name__ == "__main__":
    print(build())
