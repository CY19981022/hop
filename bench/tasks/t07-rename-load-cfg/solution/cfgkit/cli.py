"""CLI."""

from cfgkit.loader import load_config


def main(path):
    return load_config(path)["name"]
