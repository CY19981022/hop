import importlib

import pytest

from shipping.api import Parcel
from shipping.registry import all_quotes

CASES = [(2, (60, 40, 40)), (0.4, (10, 10, 10)), (22, (30, 30, 30)), (5, (100, 50, 30))]
EXPECTED = {'alder': [2754, 498, 3990, 4950], 'birch': [2821, 588, 3154, 4104], 'cedar': [3180, 700, 3600, 4800], 'dunlin': [3420, 470, 3770, 4770], 'egret': [3436, 488, 3875, 5130], 'finch': [2440, 900, 2720, 3520], 'gannet': [2434, 648, 2700, 3460], 'heron': [2988, 422, 3370, 4462], 'ibis': [2678, 800, 3000, 3920], 'jay': [2992, 454, 3370, 5450], 'kestrel': [766, 540, 3582, 1188], 'lark': [2656, 750, 2986, 3930]}


@pytest.mark.parametrize('name', sorted(EXPECTED))
def test_quote(name):
    mod = importlib.import_module(f'shipping.carriers.{name}')
    for (w, (l, wd, h)), exp in zip(CASES, EXPECTED[name]):
        q = mod.quote(Parcel(w, l, wd, h))
        assert (q.carrier, q.cents) == (name, exp)


@pytest.mark.parametrize('name', sorted(EXPECTED))
def test_legacy_shim(name):
    mod = importlib.import_module(f'shipping.carriers.{name}')
    assert mod.rate(3) == mod.quote(Parcel(3)).cents
    with pytest.raises(ValueError):
        mod.rate(0)


def test_registry_covers_all():
    qs = all_quotes(Parcel(2, 60, 40, 40))
    assert sorted(q.carrier for q in qs) == sorted(EXPECTED)
    assert [q.cents for q in qs] == sorted(q.cents for q in qs)
