"""Server."""

from cfgkit.loader import load_cfg


def start(path):
    cfg = load_cfg(path)
    return f"serving {cfg['name']}"
