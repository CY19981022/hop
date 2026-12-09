"""Server."""

from cfgkit.loader import load_config


def start(path):
    cfg = load_config(path)
    return f"serving {cfg['name']}"
