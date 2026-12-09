from sales.report import summarize

CSV = (
    "category,item,qty,price\n"
    "fruit,apple,3,0.5\n"
    "fruit,pear,2,0.75\n"
    "veg,leek,1,2.0\n"
    "veg,kale,0,3.0\n"
    "tools,saw,x,10\n"
    "toys,ball,2,1.5\n"
    "misc,gum,3,0.1\n"
)


def test_report_shape_sorting_and_skips(tmp_path):
    p = tmp_path / "o.csv"
    p.write_text(CSV)
    res = summarize(str(p))
    assert set(res) == {"rows", "skipped"}
    assert res["skipped"] == 2
    assert [tuple(r) for r in res["rows"]] == [("fruit", 3.0), ("toys", 3.0), ("veg", 2.0), ("misc", 0.3)]


def test_empty_file(tmp_path):
    p = tmp_path / "e.csv"
    p.write_text("category,item,qty,price\n")
    assert summarize(str(p)) == {"rows": [], "skipped": 0}
