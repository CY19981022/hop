"""Environment-driven settings."""

import os
from distutils.util import strtobool


def get_str(name, default=""):
    return os.environ.get(name, default)


def get_bool(name, default=False):
    v = os.environ.get(name)
    return default if v is None else bool(strtobool(v))
