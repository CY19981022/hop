"""Pack timestamps. OWNER: module E.

All "now" values in a pack come from :func:`now_rfc3339`, so a build can be made reproducible:

* ``SOURCE_DATE_EPOCH`` (the reproducible-builds convention, integer seconds since the epoch)
  pins the clock when it is set to a valid value;
* otherwise the real UTC wall clock is used, at second precision.

Two builds of the same repo a moment apart therefore differ in ``created_at`` whenever they
straddle a second boundary - callers that compare packs must pin the clock (or pass
``created_at=`` to :func:`hop.pack.build_pack`).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone


def _epoch_override() -> int | None:
    raw = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    if not raw.isdigit():
        return None
    return int(raw)


def now_utc() -> datetime:
    pinned = _epoch_override()
    if pinned is not None:
        return datetime.fromtimestamp(pinned, timezone.utc)
    return datetime.now(timezone.utc)


def now_rfc3339() -> str:
    return now_utc().isoformat(timespec="seconds")
