# Adding a tool — definition of done

Every new MCP tool (or change to one) goes through this checklist. The PR template repeats it.

## Code

1. **Service method** — add it to the `SharePointService` protocol (`services/base.py`), implement
   it in `GraphSharePointService` *and* `FakeSharePointService` (same validation and errors).
2. **Validate every identifier** with the helpers in `services/identifiers.py` (add one if
   needed). Never interpolate raw input into a Graph path.
3. **Result model** in `models.py` — this becomes the tool's output schema.
4. **Register the tool** in `tools/` with `name="sharepoint_<verb>_<noun>"`, a title, a
   description an LLM can act on, `Annotated[...]` argument descriptions and limits, and the
   right annotations. Run it through `run_tool(...)` for audit logging and standard errors.
5. **Write tools** (create/update/delete/upload): `read_only_hint=False`, `destructive_hint`
   set honestly, gated behind an explicit config flag that defaults to **off**, and a security
   review. The contract test currently asserts all tools are read-only — update that test
   deliberately when the first write tool lands.

## Tests

6. **Unit** — Graph request shape (path, query, headers) and response mapping with `respx`,
   using a recorded-shape fixture in `tests/fixtures/graph/`. Error paths: 404, 403, throttling.
7. **Fake backend** — unit tests for the fake implementation.
8. **Integration** — at least one call through the MCP client in `tests/integration/`.
9. **Regression scenario** — add or extend a file in `tests/regression/scenarios/`
   (CI fails if a tool has none).
10. **Contract snapshot** — run `scripts/update-snapshots`, review and commit the diff.
11. **Security** — new access rule? add a row to `test_security_matrix.py`.
12. **Live** — if it's read-only, add a step to `tests/live/test_live_server.py` and to the
    console's Smoke tests page (`web/static/scenarios.js`).

## Docs

13. Update the tool list in `README.md` and add an entry to `CHANGELOG.md`.
14. New Graph permission needed? Update `docs/ENTRA_SETUP.md`.

## Gate

`.\scripts\test.ps1` green locally, CI green, reviewer approved.
