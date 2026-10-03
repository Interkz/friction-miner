"""Bound transcript text without disguising omissions as source evidence."""
import re

OMISSION = re.compile(r"\n\[FRICTION EXCERPT: source=\d+ chars; middle omitted; context incomplete\]\n")


def bounded_excerpt(text, limit, source_length=None):
    if len(text) <= limit:
        return text
    total = len(text) if source_length is None else source_length
    marker = f"\n[FRICTION EXCERPT: source={total} chars; middle omitted; context incomplete]\n"
    available = limit - len(marker)
    if available < 2:
        raise ValueError("Excerpt budget too small for omission metadata")
    head = available // 2
    return text[:head] + marker + text[-(available - head):]


def contains_source_quote(quote, text):
    """Quotes must fit wholly inside one retained span, never across an omission."""
    return any(quote in span for span in OMISSION.split(text))
