import json

from cfgkit.loader import load_config


def test_load(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"name": "x"}))
    assert load_config(str(p)) == {"name": "x"}
