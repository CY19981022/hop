"""Carrier registry."""

from shipping.carriers import (
    alder,
    birch,
    cedar,
    dunlin,
    egret,
    finch,
    gannet,
    heron,
    ibis,
    jay,
    kestrel,
    lark,
)

CARRIERS = [alder, birch, cedar, dunlin, egret, finch, gannet, heron, ibis, jay, kestrel, lark]


def cheapest(weight_kg):
    """Legacy: (carrier name, cents) of the cheapest carrier."""
    return min(((c.NAME, c.rate(weight_kg)) for c in CARRIERS), key=lambda t: t[1])


def all_quotes(parcel):
    """All quotes for ``parcel``, cheapest first."""
    return sorted((c.quote(parcel) for c in CARRIERS), key=lambda q: q.cents)
