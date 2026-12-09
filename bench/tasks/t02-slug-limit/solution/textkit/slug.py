"""URL slugs."""

import re


def slugify(title: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if len(slug) <= max_len:
        return slug
    if slug[max_len] == "-":
        return slug[:max_len]
    head = slug[:max_len]
    i = head.rfind("-")
    return head[:i] if i > 0 else head
