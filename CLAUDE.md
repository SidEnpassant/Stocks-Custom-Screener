Read BUILD_SPEC.md before any work. Build one phase at a time (section 17).
After each phase: run `pytest -q`, show results, and wait for the owner's "go".
Never use Yahoo Finance, Telegram, broker APIs, or any paid API.
Every number the scanner shows must be reproducible from data/ files alone.
Keep all thresholds in config.toml; no magic numbers in code.
