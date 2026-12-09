## What and why

<!-- One or two sentences. Link the issue if there is one. -->

## Module

<!-- A-I from CONTRIBUTING.md. Keep the PR inside your module's files. -->

## Checklist

- [ ] Only files owned by my module are changed (see the ownership map in CONTRIBUTING.md)
- [ ] No change to a shared contract (`model.py`, `adapters/base.py`, CLI dispatcher, schema, `pyproject.toml`) - or this PR is titled `contract: ...` and goes through the core owner
- [ ] `pytest`, `ruff check .` and `ruff format --check .` pass locally
- [ ] Tests added/updated; fixtures contain **no real secrets and no real user content**
- [ ] Docs updated if behaviour or flags changed (README / `docs/usage*.md` / CHANGELOG)
- [ ] Commit messages follow `<module>: <imperative summary>`
