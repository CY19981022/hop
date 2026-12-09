import json
import pathlib
import re

import pytest

from cfgkit import cli, jobs, loader, server


@pytest.fixture
def cfg(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"name": "x", "jobs": [1]}))
    return str(p)


def test_modules_work(cfg):
    assert cli.main(cfg) == "x"
    assert server.start(cfg) == "serving x"
    assert jobs.run(cfg) == [1]


def test_load_config_exists(cfg):
    assert loader.load_config(cfg)["name"] == "x"


def test_alias_warns_and_forwards(cfg):
    with pytest.warns(DeprecationWarning):
        assert loader.load_cfg(cfg)["name"] == "x"


def test_no_other_module_mentions_old_name():
    pkg = pathlib.Path(loader.__file__).parent
    for f in pkg.glob("*.py"):
        if f.name == "loader.py":
            continue
        assert not re.search(r"load_cfg", f.read_text()), f.name
