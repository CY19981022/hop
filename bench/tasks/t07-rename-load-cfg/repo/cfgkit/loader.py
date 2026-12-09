"""Config loading."""

import json


def load_cfg(path):
    with open(path) as f:
        return json.load(f)
