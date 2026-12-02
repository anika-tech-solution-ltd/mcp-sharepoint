## What and why

<!-- One or two sentences. Link the issue. -->

## Checklist

- [ ] `scripts/test.ps1` (or `test.sh`) passes locally
- [ ] New/changed tool? Followed [docs/ADDING_A_TOOL.md](../docs/ADDING_A_TOOL.md):
  - [ ] unit tests (Graph request + mapping + errors) with a fixture
  - [ ] fake backend implements the same behaviour
  - [ ] regression scenario in `tests/regression/scenarios/`
  - [ ] contract snapshot regenerated and diff reviewed
- [ ] Access-control change? Row added to `tests/regression/test_security_matrix.py`
- [ ] Breaking contract change? Version bumped and called out in `CHANGELOG.md`
- [ ] Docs updated (README tool list, CHANGELOG, ENTRA_SETUP permissions)
- [ ] No secrets, tokens or tenant data in code, tests or fixtures
