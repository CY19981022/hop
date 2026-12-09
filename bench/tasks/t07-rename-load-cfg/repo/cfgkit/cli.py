"""CLI."""

from cfgkit.loader import load_cfg


def main(path):
    return load_cfg(path)["name"]
