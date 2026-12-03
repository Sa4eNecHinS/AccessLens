# Development conventions

- This is an offline review tool, not an HTTP probe. The only external network
  action is `fetch-spec` for one configured document URL without credentials or
  redirects. Do not add remote authentication, operation request generation,
  target adapters, or a TCP listener. Do not contact or modify Text-to-Masterpiece.
  Test imports with mocked transport and reviews with local synthetic inputs.
- Keep the FastAPI example in `examples/`, in-process through `TestClient`.
  Its fixed synthetic cases and identities are fixtures, not a configurable
  executor. The YAML defines expected decisions for analysis, not HTTP inputs.
- Keep the separate authentication demo limited to login and current identity
  over its private Unix socket. It does not expose the document fixture or
  connect to external targets. Do not export passwords or cookie values.
- Keep parsing, discovery, validation, case generation, analysis, and report
  formatting independent of Typer. Use synchronous code, explicit models, and
  small functions. `cli.py` owns I/O orchestration and exit codes.
- Discovery is advisory. New entries must be disabled and must never carry
  credentials. Enabled operations must be manually selected GET operations.
- Never infer a default policy or treat a denial without a positive control as
  a pass. Keep authenticated 401 and missing evidence distinct from denial.
- Input errors should explain what failed without echoing credentials, resource
  values, or raw HTTP data. JSON must contain neither real identifiers nor
  resolved request paths, tokens, cookies, headers, or response bodies.
- Add a failing regression test before changing behavior. Run
  `uv sync --locked`, `uv run --locked python -m pytest`, and
  `uv run --locked python -m ruff check .`.
  Update the README and fixtures when the public contract changes.
