"""Rebuild square.dxf: one AAMA-style block, boundary on layer 1, grade points on layer 2 with
`# n` rule text on layer 5 and a layer 5 grade reference line.

    uv run python tests/fixtures/grading/make_square.py
"""

from pathlib import Path

from ezdxf.filemanagement import new

HERE = Path(__file__).resolve().parent
CORNERS = [((0.0, 0.0), 1), ((100.0, 0.0), 2), ((100.0, 100.0), 3), ((0.0, 100.0), 4)]


def main() -> None:
    doc = new("R12")
    for name in ("1", "2", "5", "7"):
        doc.layers.add(name)
    blk = doc.blocks.new("SQUARE")
    blk.add_polyline2d([p for p, _ in CORNERS], close=True, dxfattribs={"layer": "1"})
    for p, rule in CORNERS:
        blk.add_point(p, dxfattribs={"layer": "2"})
        blk.add_text(f"# {rule}", dxfattribs={"layer": "5", "height": 2.0, "insert": p})
    blk.add_line((0.0, 0.0), (100.0, 0.0), dxfattribs={"layer": "5"})
    blk.add_line((50.0, 20.0), (50.0, 80.0), dxfattribs={"layer": "7"})
    blk.add_text("Piece Name: SQUARE", dxfattribs={"layer": "1", "height": 3.0, "insert": (20, 50)})
    doc.modelspace().add_blockref("SQUARE", (0.0, 0.0))
    msp = doc.modelspace()
    for i, line in enumerate(
        ["Style Name: SQUARE", "Sample Size: M", "Grade Rule Table: SQUARE", "Units: METRIC"]
    ):
        msp.add_text(line, dxfattribs={"layer": "1", "height": 3.0, "insert": (0, -10 - 5 * i)})
    doc.saveas(HERE / "square.dxf")


if __name__ == "__main__":
    main()
