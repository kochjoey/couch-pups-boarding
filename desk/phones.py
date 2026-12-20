"""Formatting shared by profile forms and the 0007 data migration."""

import re

_NUMBER = re.compile(
    r"(?:\+?1[\s.\-]*)?\(?([0-9]{3})\)?[\s.\-]*([0-9]{3})[\s.\-]*([0-9]{4})"
    r"(?:\s*(?:ext\.?|x|#)\s*([0-9]+))?",
    re.I,
)


def format_phone(value):
    """Preserve unfamiliar formats, including international dialling codes."""
    match = _NUMBER.fullmatch(value.strip())
    if not match:
        return value
    area, prefix, line, extension = match.groups()
    formatted = f"({area}) {prefix}-{line}"
    if extension:
        formatted += f" ext. {extension}"
    return formatted if len(formatted) <= 50 else value
