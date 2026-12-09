"""Config loading."""

import json
import warnings


def load_config(path):
    with open(path) as f:
        return json.load(f)


def load_cfg(path):
    warnings.warn("load_cfg is deprecated, use load_config", DeprecationWarning, stacklevel=2)
    return load_config(path)
