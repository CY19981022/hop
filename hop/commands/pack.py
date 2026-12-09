"""`hop pack` - build a HandoffPack. OWNER: module E."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from hop.adapters import adapter_names
from hop.commands._common import EXIT_OK, add_source_arguments, load_source_session
from hop.pack import build_pack, render_markdown, write_pack
from hop.pack.builder import DEFAULT_MAX_TOKENS

HELP = "build a handoff pack (markdown + JSON) from repo state and an agent session"


def add_arguments(p: argparse.ArgumentParser) -> None:
    add_source_arguments(p)
    p.add_argument("--to", dest="target", choices=adapter_names(), help="intended target agent")
    p.add_argument("--out", type=Path, help="output dir (default: <cwd>/.hop)")
    p.add_argument(
        "--format",
        choices=["md", "json", "both"],
        default="both",
        help="format printed by --stdout only (md|json; 'both' prints md). "
        "Without --stdout both .md and .json are always written and both paths printed.",
    )
    p.add_argument("--stdout", action="store_true", help="print to stdout instead of writing files")
    p.add_argument("--no-redact", action="store_true", help="DISABLE secret redaction (unsafe)")
    p.add_argument(
        "--rerun-tests",
        nargs="?",
        const="auto",
        default=None,
        metavar="CMD",
        help="re-run the test suite now and record the fresh result (executes project code!); "
        "CMD overrides the auto-detected command, e.g. --rerun-tests 'pytest -q tests/unit'",
    )
    p.add_argument(
        "--rerun-timeout",
        type=float,
        default=300.0,
        metavar="SEC",
        help="timeout for --rerun-tests",
    )
    p.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        metavar="N",
        help="approximate size budget of the markdown pack in tokens; 0 = unlimited "
        f"(default {DEFAULT_MAX_TOKENS})",
    )


def run(args: argparse.Namespace) -> int:
    session, rc = load_source_session(args)
    if rc is not None:
        return rc
    rerun = args.rerun_tests
    pack = build_pack(
        args.cwd,
        session,
        target=args.target,
        redact=not args.no_redact,
        rerun_tests=False if rerun is None else (True if rerun == "auto" else rerun),
        rerun_timeout=args.rerun_timeout,
        max_tokens=args.max_tokens,
    )
    if args.stdout:
        if args.format == "json":
            print(json.dumps(pack.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(render_markdown(pack), end="")
        return EXIT_OK
    md, js = write_pack(pack, args.out or Path(args.cwd) / ".hop")
    # Both files are always written; --format only affects --stdout.
    print(f"wrote {md}")
    print(f"wrote {js}")
    if args.no_redact:
        print("warning: redaction is OFF - the pack may contain secrets", file=sys.stderr)
    else:
        print(
            f"redacted {pack.redactions.count} secret(s) {pack.redactions.kinds or ''}"
            " (best-effort regex+entropy; review before sharing)"
        )
    return EXIT_OK
