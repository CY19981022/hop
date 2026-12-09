# Security policy

## Reporting a vulnerability

Please **do not** open a public issue for a security problem. Use GitHub's private vulnerability reporting
("Security" tab → "Report a vulnerability") on the project repository. <!-- TODO: confirm private reporting is
enabled on the public repo, or add a contact address. -->

Please include: the Hop version (`hop --version`), your OS and Python version, what you did, what you expected and
what happened. Do **not** attach real secrets or real agent sessions - minimise or fabricate the data.
We aim to acknowledge reports within a few days; Hop is pre-1.0 and maintained on a best-effort basis.

## What counts as a security issue

- A secret pattern that should be redacted but is written into a pack (`.hop/pack-*.md|json`).
- Hop writing to, locking or modifying an agent's own session store (it must be read-only).
- Hop making a network request (it must not).
- Command or path injection through session content, branch names, file names or pack text.
- A pack being written somewhere that gets committed or shared by default.

Redaction is **best-effort regex** (`hop/pack/redact.py`), not a guarantee: a missed secret *shape* is a
bug we want to hear about, but treat packs as sensitive regardless - they can contain proprietary diffs.

## Handling packs safely

- Packs live in `<repo>/.hop/`, which ignores itself (`.gitignore` = `*`). Keep it that way.
- Review a pack before pasting it anywhere. Delete old packs you no longer need.
- Use `--no-redact` only for local debugging and never share the result.
- If a secret leaked into a pack that left your machine, **rotate the secret**; deleting the file is not enough.

## Supported versions

Only the latest commit on `main` / the latest release (pre-release `0.1.x` for now).
