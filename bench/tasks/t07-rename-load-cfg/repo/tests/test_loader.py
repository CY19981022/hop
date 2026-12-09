import json

from cfgkit.loader import load_cfg


def test_load(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"name": "x"}))
    assert load_cfg(str(p)) == {"name": "x"}
