def price(base, qty, member=False):
    total = base * qty
    if member:
        total *= 0.9
    return round(total, 2)
