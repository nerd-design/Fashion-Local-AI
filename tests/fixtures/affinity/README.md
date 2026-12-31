# Real Affinity round-trip files

Draft files from `fdx poc` (`original/`), opened in Affinity, notch edited, exported with default settings.

| File | What Affinity did |
|---|---|
| `…front-bodice.svg` | px at 72 DPI via a `matrix(2.834646 …)` on every layer, `<rect>` shapes, layer names kept as `id` plus `affinity:id` on renamed duplicates (`PIECEFRONT1`), metadata and `data-*` dropped. NOTCH layer moved −38 px (−13.406 mm) in x. |
| `…front-bodice.dxf` | DXF R2018, bare-CR line endings mixed with CRLF, layer names and colors kept, **all text converted to curves** (SPLINE/LWPOLYLINE), drill circle as SPLINE, no XDATA, empty `$PROJECTNAME`. NOTCH layer moved −2.455 mm in x. |

In both files all notches moved together because they were drawn as one group/path.
