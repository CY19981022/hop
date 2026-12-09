from report.export import export_for_finance, to_csv


def test_finance_format():
    out = export_for_finance([("2026-01", 1234.5), ("2026-02", 0.125), ("2026-03", 7)])
    assert out.splitlines() == ["Monat;Summe", "2026-01;1234,50", "2026-02;0,12", "2026-03;7,00"]


def test_empty():
    assert export_for_finance([]).splitlines() == ["Monat;Summe"]


def test_generic_csv_unchanged():
    assert to_csv([("2026-01", 1.5)]) == "month,total\n2026-01,1.50\n"
