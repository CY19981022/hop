from report.export import to_csv


def test_to_csv():
    assert to_csv([("2026-01", 1.5)]) == "month,total\n2026-01,1.50\n"
