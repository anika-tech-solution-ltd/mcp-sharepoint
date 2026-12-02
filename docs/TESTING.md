# Testing strategy and regression pack

## Test suites

| Suite | Marker | Where | What it covers | Runs |
|---|---|---|---|---|
| Unit | `unit` | `tests/unit/` | One module at a time: config, Graph client (retry/throttle/errors), identifiers, services, allowlists, token verifier, CLI | every commit, CI |
| Integration | `integration` | `tests/integration/` | The assembled server: real MCP client ↔ server, and HTTP through all middleware with Entra tokens | every commit, CI |
| **Regression pack** | `regression` | `tests/regression/` | Contract snapshot, security matrix, end-to-end scenarios | every commit, CI, before every merge |
| Live | `live` | `tests/live/` | A deployed server + real tenant (read-only) | after every deploy (opt-in) |

No test touches the network except `live`. Graph is mocked with `respx` using recorded-shape
fixtures in `tests/fixtures/graph/`; end-to-end scenarios use the built-in fake backend.

## Running

```powershell
.\scripts\test.ps1            # full gate: lint, format, unit+integration (85% coverage gate), regression
.\scripts\test.ps1 -Quick     # unit only
.\scripts\regression.ps1      # regression pack -> reports/regression.xml (JUnit)
.\scripts\smoke-test.ps1 -Url https://<service-url> -TokenFile token.txt   # live, read-only
```

Bash equivalents live alongside (`scripts/*.sh`). Plain pytest works too: `pytest -m regression -v`.

## The regression pack

### 1. Tool contract snapshot — `test_tool_contract.py`

`tests/regression/snapshots/tools_contract.json` is the golden copy of everything an MCP client
sees: tool names, titles, descriptions, annotations, input schemas, output schemas. Any change
fails the build with a diff.

- **Intentional change?** Run `scripts/update-snapshots.ps1`, review `git diff`, commit the
  snapshot with the code. Reviewers then see the contract change explicitly in the PR.
- **Breaking change** (tool removed/renamed, argument removed/renamed/made required, output field
  removed): bump the minor version and note it in `CHANGELOG.md`.

### 2. Security matrix — `test_security_matrix.py`

A table of request shapes against a production-shaped app: valid user, automation app, gmail
user, look-alike domain, guest UPN, other tenant, wrong audience, missing scope, expired, forged,
foreign/look-alike/downgraded/null origins, DNS-rebinding host… each with its expected HTTP
status. **Add a row** for every new access rule or bypass you think of.

### 3. Scenarios — `scenarios/*.json`

Data-driven end-to-end flows run through the real MCP client. No Python needed to add one:

```json
[
  {
    "name": "search finds the HR site",
    "tool": "sharepoint_list_sites",
    "args": {"search": "human"},
    "expect": {"length": {"sites": 1}, "equals": {"sites.0.name": "hr"}},
    "save": {"hr_site": "sites.0.id"}
  },
  {
    "name": "lists for that site",
    "tool": "sharepoint_list_lists",
    "args": {"site": "{hr_site}"},
    "expect": {"contains": {"lists.*.display_name": "Policies"}}
  }
]
```

Expectations: `is_error`, `error_code`, `equals`, `length`, `contains`, `absent`. Paths use dots,
numeric indexes and `*`. `save` captures values for later steps as `{name}`.

A meta-test fails if any registered tool has no scenario — so a new tool cannot be merged
without regression coverage.

## Test console

Run `.\scripts\dev.ps1` and open http://127.0.0.1:8080/console/ (fake backend, no auth), or use
`/console/` on a deployed server with a token. Pages: **Overview** (health, config, token,
connection test), **Tool explorer** (schema-driven forms), **Smoke tests** (one-click post-deploy
checks, including auth rejection and the pagination token-leak guard).

## CI

`.github/workflows/ci.yml` runs lint, unit+integration (Python 3.11–3.13, coverage gate) and the
regression pack on every push and PR, then builds the container image.
