# Intake quality check (M4.4)

- `briefs/`: 10 briefs (clean, misspelled, fit, lengths, details only, unsupported garment, prompt injection).
- `cases.json`: expected ranges and flags per brief (starter judgement; tune them).
- `run_eval.py`: `uv run python tests/eval/intake/run_eval.py` (live, about 2 US cents a brief; `--save` stores the answers here) or `--replay` (free, regrades `recordings/`).
- `recordings/`: the saved live answers and their verdicts (`grades.json`); `tests/e2e/test_intake_eval.py` replays them in CI.
- `RESULTS.md`: the latest report and the run history.

Grading is rule-based, not model-graded. Target: at least 8 of 10 pass.
