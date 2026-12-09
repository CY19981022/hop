"""CLI subcommands. Each module exposes ``HELP``, ``add_arguments(parser)`` and ``run(args) -> int``.

OWNERS: pack.py -> E; resume.py, watch.py -> F; mcp.py, install_integrations.py (forwarder to hop.mcp.install) -> G; list.py, doctor.py, _common.py -> A.
``hop/cli.py`` (core) only discovers this table, so module owners add flags in their own file
without touching shared code.
"""

COMMANDS = ["pack", "resume", "watch", "list", "doctor", "mcp", "install-integrations"]
