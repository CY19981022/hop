# Example handoff pack

`handoff-pack.example.md` / `handoff-pack.example.json` are generated samples of a Hop handoff pack
(claude → codex) built from the synthetic Claude fixture session in `tests/fixtures/claude/`.
Do not edit them by hand.

## Reproduce (from the repository root)

```bash
python scripts/gen_pack_example.py            # rewrite both files
python scripts/gen_pack_example.py --check    # exit 1 if they are out of date
python scripts/gen_pack_example.py --out DIR  # write them elsewhere
```

The output is deterministic: timestamps and the git identity are fixed and git runs with your
global/system config disabled. `tests/test_pack_example.py` regenerates the files into a temporary
directory and checks that they are identical to the committed ones.

Owner: module E (pack builder).
