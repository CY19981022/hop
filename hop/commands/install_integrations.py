"""`hop install-integrations` - forwarder to ``hop.mcp.install``. OWNER: module G.

The command name contains a hyphen, so ``hop/cli.py`` maps it to this module
(``install-integrations`` -> ``hop.commands.install_integrations``).
"""

from hop.mcp.install import HELP, add_arguments, run

__all__ = ["HELP", "add_arguments", "run"]
