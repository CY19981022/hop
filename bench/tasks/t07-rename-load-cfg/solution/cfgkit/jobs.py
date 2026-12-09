"""Jobs."""

from cfgkit import loader


def run(path):
    return loader.load_config(path)["jobs"]
