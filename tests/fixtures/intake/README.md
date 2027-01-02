# Intake fixtures (M4, M5.4)

- `brief_basic.json`: sample design brief. Its image `front.png` is made by the test (no binary in git).
- `replay_basic.json`: **live recording** (2027-01-02, `claude-sonnet-5-5`, effort medium, prompt `intake-prompt/6`, measured block) for `brief_basic.json` plus the test-made `front.png`. Its digest matches, so tests replay it with `strict=True`. Re-record after a prompt or brief change: `uv run python tests/fixtures/intake/record.py`.
