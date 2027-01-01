# AAMA reference fixtures

Made with Seamly2D 2026.12.28.131 from `seamly2d_ref.sm2d` (two pieces, notches, grainline, dart, label, anchor).

```sh
Seamly2D -b ref -d out -f 20 --exportOnlyDetails seamly2d_ref.sm2d   # R12 AAMA
Seamly2D -b ref -d out -f 21 --exportOnlyDetails seamly2d_ref.sm2d   # "R13" AAMA (writes AC1014)
Seamly2D -b ref -d out -f 27 --exportOnlyDetails seamly2d_ref.sm2d   # 2013 AAMA
```

Findings: [`packages/exporters/AAMA.md`](../../../packages/exporters/AAMA.md).
