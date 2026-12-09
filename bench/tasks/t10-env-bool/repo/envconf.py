"""Environment-driven settings."""

import os


def get_str(name, default=""):
    return os.environ.get(name, default)
