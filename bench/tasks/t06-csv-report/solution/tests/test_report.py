from sales.report import summarize


def test_sample():
    res = summarize("data/sample.csv")
    assert res["skipped"] == 0
    assert [tuple(r) for r in res["rows"]] == [("fruit", 1.5), ("veg", 2.0)][::-1]
