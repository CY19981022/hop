#!/usr/bin/env python3
"""Regenerate schemas/handoff-pack.schema.json from hop/model.py (core owner only)."""

import json
from pathlib import Path

from hop.model import handoff_pack_schema

out = Path(__file__).resolve().parent.parent / "schemas" / "handoff-pack.schema.json"
out.write_text(
    json.dumps(handoff_pack_schema(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
)
print(f"wrote {out}")
