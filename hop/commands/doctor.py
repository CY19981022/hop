"""`hop doctor` - environment report. OWNER: module A."""

from __future__ import annotations

import argparse
import shutil
import sys

import hop
from hop.adapters import all_adapters
from hop.commands._common import EXIT_OK

HELP = "check python/git and which agent CLIs and session stores are present"


def add_arguments(p: argparse.ArgumentParser) -> None:
    pass


def run(args: argparse.Namespace) -> int:
    print(f"hop {hop.__version__}  python {sys.version.split()[0]}")
    print(f"git: {shutil.which('git') or 'NOT FOUND (required for packs)'}")
    print()
    print(f"{'agent':<10} {'cli':<28} {'session store':<14} adapter")
    for ad in all_adapters():
        cli = ad.cli_path() or "not on PATH"
        store = "found" if ad.detect() else "missing"
        impl = "ready" if ad.implemented else "stub (not implemented yet)"
        print(f"{ad.name:<10} {cli:<28} {store:<14} {impl}")
    return EXIT_OK
