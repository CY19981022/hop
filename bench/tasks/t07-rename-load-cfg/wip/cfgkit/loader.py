"""Config loading."""

import json


def load_config(path):
    with open(path) as f:
        return json.load(f)


load_cfg = load_config
