"""Round-Trip Vector Contract: SVG/DXF writers and readers, calibration, damage simulator."""

from .block import BlockError, block_from_spec
from .compare import compare_ir
from .dxf_io import read_dxf, write_dxf
from .recover import IngestError, IngestReport, IngestResult
from .sample import bodice_from_spec, front_from_spec
from .store import Draft, DraftNotFound, DraftStore, LocalDraftStore
from .svg_io import read_svg, write_svg

__all__ = [
    "Draft",
    "DraftNotFound",
    "DraftStore",
    "IngestError",
    "IngestReport",
    "IngestResult",
    "LocalDraftStore",
    "BlockError",
    "block_from_spec",
    "bodice_from_spec",
    "front_from_spec",
    "compare_ir",
    "read_dxf",
    "read_svg",
    "write_dxf",
    "write_svg",
]
