import builtins
import json
import os

import pytest

import rates.service as svc


@pytest.fixture
def rates_file():
    p = svc.RATES_FILE
    orig = p.read_text()
    yield p
    p.write_text(orig)


def _count_opens(monkeypatch):
    calls = []
    real = builtins.open

    def spy(file, *a, **k):
        if str(file).endswith('rates.json'):
            calls.append(file)
        return real(file, *a, **k)

    monkeypatch.setattr(builtins, 'open', spy)
    return calls


def test_values_and_unknown():
    assert svc.get_rate('USD') == 1.08
    with pytest.raises(KeyError):
        svc.get_rate('XXX')


def test_does_not_reread_unchanged_file(monkeypatch):
    svc.get_rate('EUR')
    calls = _count_opens(monkeypatch)
    for _ in range(200):
        svc.get_rate('USD')
    assert len(calls) <= 1


def test_runtime_edit_applies_immediately(rates_file):
    assert svc.get_rate('USD') == 1.08
    data = json.loads(rates_file.read_text())
    data['USD'] = 1.25
    rates_file.write_text(json.dumps(data))
    st = os.stat(rates_file)
    os.utime(rates_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert svc.get_rate('USD') == 1.25
