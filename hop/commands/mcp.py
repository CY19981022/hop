"""`hop mcp` - run the Hop MCP server over stdio. OWNER: module G.

hop mcp                               serve MCP on stdin/stdout (what agents spawn)
hop mcp tools                         list the tools the server exposes
hop mcp config --agent X              print how to register the server with agent X
hop mcp install-integrations ...      same as ``hop install-integrations`` (see hop.mcp.install)
"""

from __future__ import annotations

import argparse
import json

from hop.commands._common import EXIT_OK
from hop.mcp import install
from hop.mcp.protocol import serve_stdio
from hop.mcp.tools import TOOLS

HELP = "run the Hop MCP server (stdio) so agents can call pack/resume themselves"


def add_arguments(p: argparse.ArgumentParser) -> None:
    sub = p.add_subparsers(dest="mcp_command", metavar="[serve|tools|config|install-integrations]")
    sub.add_parser("serve", help="serve MCP over stdio (default when no subcommand is given)")
    sub.add_parser("tools", help="list the MCP tools (name + description)")
    cfg = sub.add_parser("config", help="show how to register the MCP server with an agent")
    cfg.add_argument("--agent", choices=list(install.AGENTS), help="only this agent")
    ins = sub.add_parser("install-integrations", help=install.HELP)
    install.add_arguments(ins)


def run(args: argparse.Namespace) -> int:
    cmd = getattr(args, "mcp_command", None)
    if cmd == "install-integrations":
        return install.run(args)
    if cmd == "tools":
        for t in TOOLS.values():
            print(f"{t.name}: {t.description}")
        return EXIT_OK
    if cmd == "config":
        agents = [args.agent] if args.agent else list(install.AGENTS)
        for a in agents:
            print(f"{a}: {install.MCP_HINTS[a]}")
        print("generic stdio server entry: " + json.dumps({"command": "hop", "args": ["mcp"]}))
        return EXIT_OK
    return serve_stdio()
