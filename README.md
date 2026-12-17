# AccessLens — object-level access checks

AccessLens compares an explicit YAML policy against HTTP status observations.
It supports two sources: an in-process FastAPI fixture with cookie login, or
an existing observation file. Both use the same OpenAPI validation, generated
cases, positive controls, terminal tables and JSON results. There is no
general HTTP executor. Only `fetch-spec` can contact an external service,
to import one specification document. No deployment or TTM is needed.

## Local HTTP demo and offline replay

Run from the repository root with Python 3.11+ and uv. `uv sync --locked`
includes the development dependencies used by the examples. The `work`
directory keeps outputs separate on repeated runs.

```sh
uv sync --locked
mkdir -p reports
work=$(mktemp -d reports/review-XXXXXX)
config=examples/local-demo.config.yaml
uv run --locked api-tester discover "$config" -o "$work/template.yaml"
uv run --locked api-tester validate "$work/template.yaml"
uv run --locked api-tester validate "$config"
uv run --locked python -m examples.local_demo --config "$config" \
  --execute-http correct --output-dir "$work/correct"
uv run --locked api-tester run "$config" \
  --observations "$work"/correct/run-*/correct.observations.yaml -o "$work/replay.json"
# Intentional exit 1: the second fixture grants an extra read.
uv run --locked python -m examples.local_demo --config "$config" \
  --execute-http incorrect --output-dir "$work/incorrect"
```

`discover` writes a **disabled** template. Review candidates manually; the
bundled config is the completed example, not the output of discovery. The
`--execute-http` flag belongs to `examples.local_demo`, not to `api-tester run`.
The latter always requires `--observations` and never issues HTTP requests.
For a single scenario, exit `0` means all pass, `1` means at least one
non-pass, and `2` means input/output error. For a combined demonstration:

```sh
uv run --locked python -m examples.local_demo
```

`examples/documents.py` builds a fresh app for each state. It reuses the
session logic of `examples/auth_server.py` for login, identity and document
access. `examples/local_demo.py` validates the policy, then uses three separate
HTTPX-backed FastAPI `TestClient` instances, without redirects or TCP. The
two users each POST to `/demo/login` with an ephemeral password and verify
the returned session via GET `/demo/me`. The anonymous client never logs in.
Failed verification skips that user's reads. Owner GETs precede other reads;
the actual statuses become `Evidence`. The app's ACL is independent of YAML.

| Scenario | Expected report |
| --- | --- |
| `correct` | 6 `PASS`. The non-owner's read returns 403. |
| `incorrect` | 5 `PASS`, 1 `FAIL / UNEXPECTED_ALLOW`. The same read returns 200. |

The combined command exits 0 after writing both reports, including the
intentional violation. Each run creates a `run-*` subdirectory under
`reports/local-demo` or `--output-dir`, with `<state>.json` and replayable
`<state>.observations.yaml`. Neither contains passwords, cookies or response
bodies. `analysis_seconds` covers only the analyzer, not HTTP execution.

### Example policy

This example belongs next to `examples/openapi.local-demo.yaml`. For local
HTTP, the enabled route, parameter values, aliases, login modes and complete
matrix must match the fixed two-document fixture. YAML specifies expectations,
not HTTP inputs. Changing an expectation does not change the app or the reads.
For other resources and operations use offline review.

```yaml
target: {openapi_file: openapi.local-demo.yaml}
subjects:
  user_a: {auth: {type: login}}
  user_b: {auth: {type: login}}
  anonymous: {auth: {type: none}}
operations:
  - path: /demo/documents/{document_id}
    method: GET
    enabled: true
    resources:
      doc_a: {document_id: 101}
      doc_b: {document_id: 102}
policies:
  default: deny
  allow:
    - {subject: user_a, resources: [doc_a]}
    - {subject: user_b, resources: [doc_b]}
response_analysis:
  allow_statuses: [200]
  deny_statuses: [401, 403, 404]
```

## Reproduce the comparison

```sh
uv run --locked python -m examples.compare --repeats 6 --output reports/comparison.json
uv run --locked python -m pytest examples/pytest_acl.py -q -k acl_correct_
# Standalone negative demonstration: seven intentional assertion failures, exit 1.
uv run --locked python -m pytest examples/pytest_acl.py -q -k acl_incorrect_ --tb=no
```

Choose a new output file on subsequent runs. `examples/pytest_acl.py` is an
independent parameterized pytest suite, outside normal project test discovery.
It shares only the synthetic fixture and corpus with the AccessLens checks.
`examples/compare.py` runs both methods on 2, 10 and 50 documents in both
states. It records individual times and medians, coverage of subject/object
pairs, detected grants, false positives/negatives and unresolved checks.
Each method gets a warm-up; timed pairs alternate order. Startup, collection,
OpenAPI/YAML preparation and final report rendering are excluded. See the
[experiment report](docs/experiment.md) and [raw measurements](docs/comparison.json).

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
| `subjects.<alias>.auth.type` | Offline: `none` (anonymous), `bearer`, `cookie`, or `login` with recorded verification. Local fixture: `login` and `none` only. Credentials are never accepted in YAML. |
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

- Local execution is limited to fixed synthetic document GETs through
  `TestClient`, with login and identity checks as setup. No arbitrary request
  paths, query parameters, remote targets or network latency measurements.
  The separate Unix socket service is authentication-only. Do not deploy either example.
- The locked Starlette version warns that its `httpx` backend is deprecated.
  Both suites deliberately use this same backend; recheck compatibility before upgrading.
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
