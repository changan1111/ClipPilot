"""Story names, as in V3: DDMMYY_SLUG_HHMM (for example 281126_FLOOD_1432).

The slug is upper-cased with anything outside letters, digits, dash and underscore turned into an underscore. A slug that already
starts with a six-digit date and an underscore (281126_FLOOD) keeps it and only gets the time added."""
from __future__ import annotations

import re
from datetime import datetime


def story_slug(text) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(text)).upper() or "NEWS"


def story_name(slug, now: datetime | None = None) -> str:
    slug = story_slug(slug)
    now = now or datetime.now()
    return f"{slug}_{now:%H%M}" if re.match(r"^\d{6}_", slug) else f"{now:%d%m%y}_{slug}_{now:%H%M}"
