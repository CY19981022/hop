from sales.report import summarize


def test_sample_has_two_categories():
    assert len(summarize("data/sample.csv")) == 2
