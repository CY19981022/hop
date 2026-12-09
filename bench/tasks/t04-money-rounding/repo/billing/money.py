"""Money formatting."""


def format_money(x) -> str:
    return f"{round(x, 2):.2f}"
