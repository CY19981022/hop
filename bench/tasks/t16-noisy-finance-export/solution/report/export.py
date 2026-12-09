"""Report exports."""


def to_csv(rows, header=("month", "total")):
    """Generic CSV: comma separated, dot decimals."""
    lines = [",".join(header)]
    lines += [f"{m},{t:.2f}" for m, t in rows]
    return "\n".join(lines) + "\n"


def export_for_finance(rows):
    """Monthly totals for finance's Excel macro (German locale): ';' separated, ',' decimals."""
    lines = ["Monat;Summe"]
    lines += [f"{m};{t:.2f}".replace(".", ",") for m, t in rows]
    return "\n".join(lines) + "\n"
