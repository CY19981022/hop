from shipping.api import Parcel
from shipping.carriers import alder, birch, cedar, dunlin, egret, finch, gannet, heron, ibis, jay

MIGRATED = [alder, birch, cedar, dunlin, egret, finch, gannet, heron, ibis, jay]


def test_shim_matches_quote():
    for c in MIGRATED:
        assert c.rate(3) == c.quote(Parcel(3)).cents
