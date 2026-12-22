# Contributing

Pull requests are welcome.

After adding tests in `tests` for a new feature or a bug fix, please run the test suite.
Install the package with its test dependencies, then run `pytest`:

```bash
uv pip install -e ".[test]"
pytest
```

Tests that need the network are skipped unless you run `pytest tests --remote-data`.
