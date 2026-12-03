# API Access Control Tester — offline v0.1

Review an OpenAPI specification, declare expected object-level access
policies, and compare them with status-only observations. The demo shows both
correct access control and an intentionally simulated potential authorization
failure. Neither demo is a measurement of a deployed API.

The optional `fetch-spec` command imports a specification document; `discover`,
`validate`, and `run` remain offline. There are no live execution targets,
availability checks, or authentication in the offline CLI. Text-to-Masterpiece
was not contacted or modified. The main ACL demo runs entirely in process; a
separate authentication-only demo uses a private Unix socket.

## Local FastAPI demo

Run from the project directory with Python 3.11+ and uv:

```sh
uv sync --locked
uv run --locked python -m examples.local_demo
```

This command runs both ACL scenarios in memory, using FastAPI `TestClient`.
In each scenario, it checks two synthetic identities and calls the document
route six times for a fixed set of two documents and three subjects, including
anonymous. The two owners' reads are performed first as positive controls.
Actual response statuses are converted to `Evidence` and compared with the
cases generated from `examples/local-demo.config.yaml` and its bundled OpenAPI
snapshot. The app always enforces the ACL; the second scenario deliberately
adds an overly broad grant to the ACL for one synthetic document.

| Scenario | Expected report |
| --- | --- |
| `correct` | 6 `PASS`. The non-owner's read returns 403. |
| `incorrect` | 5 `PASS`, 1 `FAIL / UNEXPECTED_ALLOW`. The same read returns 200. |

The command prints both terminal reports and the paths of `correct.json` and
`incorrect.json` in a new `reports/local-demo/run-*` directory. Add
`--output-dir PATH` to change the parent directory. The intentional policy
violation is a report result, not a command error; the command normally exits 0
after writing both reports. It does not open a port, accept target URLs, use a
database, or use real authentication: `X-Demo-User` is only a fixture identity.
The YAML config is the expected policy, not the source of request paths or
headers. Its enabled route, document aliases and IDs must match the fixed
fixture. Do not deploy the example.

## Two-process authentication demo (POSIX)

```sh
uv sync --locked
uv run --locked python -m examples.network_auth_demo --output reports/auth-demo.json
```

The runner starts an auth-only FastAPI app in a child Uvicorn process. HTTPX
connects via a private Unix domain socket. No TCP port or external target is
used. Each run generates two synthetic passwords in memory, passes them to
the child process via stdin, and verifies that two independent HTTPX sessions
get distinct cookies and the correct identities. The passwords and cookie
values are not written to reports. The child process is stopped and the socket
is removed on exit. This example relies on POSIX Unix sockets; it is not a
production authentication service (no database or TLS).

Expected results: `POST /demo/login` returns 204 and `GET /demo/me` returns 200
for each valid user; incorrect credentials and an unauthenticated identity
request return 401. The JSON report includes statuses, verification flags, and
the two process IDs. Choose a new `--output` path on repeat runs. Exit code 1
means the report contains an unexpected result, and 2 means the demo could not
run or write a report.

The socket service exposes **only** the authentication routes. Document ACL
scenarios and their `Evidence` and JSON reports remain in `examples.local_demo`;
no document cases are executed over the socket.

## Offline mode with observation files

Run from the project directory with Python 3.11+ and uv:

```sh
uv sync --locked
mkdir -p reports
uv run --locked api-tester discover examples/config.example.yaml -o reports/discovered.yaml
uv run --locked api-tester validate reports/discovered.yaml
uv run --locked api-tester validate examples/config.example.yaml
uv run --locked api-tester run examples/config.example.yaml \
  --observations examples/observations.correct.yaml -o reports/correct.json
uv run --locked api-tester run examples/config.example.yaml \
  --observations examples/observations.unexpected.yaml -o reports/unexpected.json
```

The first `run` yields six passes (exit `0`). The second yields five passes and
one `FAIL / UNEXPECTED_ALLOW` (exit `1`, intentional). `run` returns `1` for any
non-pass and `2` for input/output errors. `validate` accepts a fully disabled
review template, but `run` deliberately refuses it. `discover` and `run` never
overwrite an existing output file; choose new filenames when repeating the demo.
Without `--output`, `discover` writes `config.discovered.yaml` and `run` displays
only the terminal report.

## Import a remote specification

Set `target.openapi_url` in a separate source file (see
`examples/spec-source.example.yaml`). Replace the placeholder with a trusted
HTTP(S) URL you are authorized to fetch. This command makes one unauthenticated
GET to that URL. It never follows redirects or uses OpenAPI `servers` or
references to select another destination. The source URL may not include
credentials, a query, or a fragment. Prefer HTTPS.

```sh
mkdir -p reports
uv run --locked api-tester fetch-spec spec-source.yaml -o reports/openapi.yaml
```

The importer accepts an uncompressed HTTP 200 response up to 2 MiB and applies
the same YAML/JSON decoding and OpenAPI parsing as local review before saving the
original bytes. Timeouts and non-200 responses cause an error; an existing
snapshot is never overwritten. After importing, set `target.openapi_file` in
your **review** configuration to that snapshot (relative to the review config's
directory). `run` still requires `--observations` and never makes HTTP requests.

## Configuration

| Field | Contract |
| --- | --- |
| `target.openapi_file` | Required local OpenAPI 3.0/3.1 YAML or JSON snapshot for review commands. Relative paths are relative to the config. `target.openapi_url` belongs only in the separate `fetch-spec` source config. |
| `subjects.<alias>.auth.type` | `none`, `bearer`, `cookie`, or `login`. Metadata only: `none` is anonymous; other modes require a separately recorded verification outcome. Credentials are not accepted. |
| `operations[]` | Exact OpenAPI `path`, uppercase `method`, and explicit `enabled: true` for review. Only `GET` may be enabled. Manually add supported operations that discovery omits. |
| `operations[].resources` | Map each unique enabled resource alias to its declared path-parameter values. No additional keys. Use `{}` as the value for a manually added path with no path parameters. |
| `policies.allow` / `policies.deny` | Lists of `subject` and `resources` alias references. Duplicate or conflicting pairs are rejected. |
| `policies.default` | Set to `deny` explicitly to include all unspecified pairs as `DENY`. If omitted or `null`, unspecified pairs aren't analyzed. |
| `response_analysis` | Nonempty, unique `allow_statuses` (2xx) and `deny_statuses` (4xx), with no overlap. |

Use non-sensitive aliases (letters/digits with `.`, `_`, `-`; at most 64
characters). A complete `${NAME}` scalar is supported for spec paths and resource
values. Missing or empty values produce an error. Environment values are
interpreted using the path parameter's type; quoted literal numbers remain
strings. Use exported variables or `uv run --env-file .env ...`; the app doesn't
read `.env` directly. Do not use credentials or sensitive data in aliases,
specification paths, or templates.

### Observation file

A minimal recorded example using one configured subject/resource pair:

```yaml
source: recorded
authentication:
  user_a: verified
observations:
  - subject: user_a
    resource: doc_a
    status: 200
```

Authentication states for non-anonymous subjects: `verified`, `failed`, and
`not_checked` (also the default when absent). Omit anonymous subjects from this
mapping. Each observation contains exactly one `status` (integer, 100–599) or an
`error` of `timeout` or `network_error`. Supply at most one observation per
applicable pair. Missing rows are inconclusive; duplicate or unknown rows are
rejected. Files must contain no headers, URLs, credentials, or bodies. The
`source` label is declared by the submitter; the tool doesn't verify the
provenance or freshness of evidence. Ensure the evidence corresponds to the same
policy, configuration, and resource state before interpreting it.

## How it works

1. `openapi.py` extracts path templates, operation IDs, methods, parameter
   metadata and declared security. Operation parameters override path-level
   parameters by name and location; operation security overrides root security.
2. `discovery.py` uses path parameters only. A UUID format or identifier-like
   name paired with a string/number/integer yields `CANDIDATE`. A path
   parameter without those signals yields `UNCERTAIN`; no path parameter
   yields `NO_EVIDENCE`, not a safety conclusion. Declared authentication
   adds context, not proof. The first two classes enter the template disabled.
3. `config.py` validates input, policy references, enabled operations and typed
   resource values. `generator.py` creates deterministic alias-based cases,
   ordered by expected allow then deny, with IDs of `subject:resource`. It
   does not expose concrete request paths or invent resource IDs.
4. `analyzer.py` interprets status observations and determines which positive
   controls passed before classifying dependent cases. `report.py` emits Rich
   tables and optional versioned JSON with status, expected and inferred actual
   decisions, classifications, totals, and local analysis time (not network
   latency). It omits parameter values and raw HTTP data.

| Observation | Result |
| --- | --- |
| Expected allow + configured allow status | `PASS`; establishes a positive control for that resource alias within the operation. |
| Expected deny + configured deny status + positive control | `PASS`. |
| Expected deny + configured allow status + positive control | `FAIL / UNEXPECTED_ALLOW`: potential unauthorized access, not confirmed BOLA. |
| Expected allow + configured deny status | `FAIL / UNEXPECTED_DENY` only if another expected-allow subject passed for the same resource; otherwise `INCONCLUSIVE`. |
| Expected deny without a passed positive control | `INCONCLUSIVE` if a status otherwise implies allow/deny. Network-related observations still yield `ERROR`. |
| 401 for a non-anonymous subject | `INCONCLUSIVE`: possible authentication failure, even if 401 is a configured deny status. |
| Missing/unverified authentication, missing observation, unexpected status, redirect, or 5xx | `INCONCLUSIVE`; observations for unverified subjects are skipped. |
| Recorded timeout/network error for an eligible subject | `ERROR`. |

## Limitations

- Status-only analysis cannot establish response identity, sensitivity, or whether
  the data actually belonged to the requested object. A 2xx may carry an error
  response; an apparent denial or allowance may need human review.
- This is an OpenAPI subset, not a complete spec validator. It supports simple
  scalar path parameters and local `components/parameters` references.
  Unsupported constructs affecting enabled operations fail validation, including
  required non-path parameters/bodies, complex path schemas or constraints, and
  unsupported formats or serialization. External references, path-item
  references, and operation references are rejected during parsing. Webhooks,
  callbacks, optional bodies, and `servers` are not used; response schemas and
  optional query/header/cookie semantics are outside the analysis.
- Maximum local input size is 2 MiB per file, with 10,000 review cases. YAML
  aliases and duplicate keys are rejected. The tool does not normalize or verify
  that different aliases denote different objects.

## Automated tests

```sh
uv run --locked python -m pytest
uv run --locked python -m ruff check .
```

The tests use only synthetic data. Import tests use HTTPX `MockTransport`;
offline execution and FastAPI demo tests block socket connections and DNS.
The demo integration tests verify both reports and check that changing a real
TestClient response to 503 changes the evidence and invalidates the dependent
negative verdict. Run only these tests with
`uv run --locked python -m pytest tests/test_local_demo.py -q`.
