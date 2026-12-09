# SPDX-License-Identifier: MIT
"""Mask credentials in provider messages."""

import re

__all__ = ["redact_text"]

_REDACTED = "[REDACTED]"
_BEARER = re.compile(r"Bearer[ \t]+", re.IGNORECASE)
_UNQUOTED_VALUE = r"""[^\s"'&,;<>()[\]{}]+"""

_CREDENTIALS = re.compile(
    r"""(?P<scheme>(?i:https?://))[^:\s/@?#"'<>]+:[^\s/@?#"'<>]*@"""
    r"""|(?P<field>(?<![\w-])(?i:api[-_]?key|x-api-key|x-goog-api-key|"""
    r"""access_token|password|client_secret|token|authorization)["']?[ \t]*[:=][ \t]*)"""
    r"""(?P<value>"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|"""
    rf"""(?:(?i:Bearer|Basic)[ \t]+)?{_UNQUOTED_VALUE})"""
    rf"|(?P<bearer>\b(?i:{_BEARER.pattern})){_UNQUOTED_VALUE}"
    r"|sk-[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9_]{12,}"
)


def _mask(match: re.Match[str]) -> str:
    if match["scheme"]:
        return f"{match['scheme']}{_REDACTED}@"

    if match["field"]:
        value = match["value"]
        quote = value[0] if value[0] in "\"'" else ""
        if quote:
            value = value[1:-1]
        if not value:
            return match[0]
        bearer = _BEARER.match(value)
        prefix = bearer[0] if bearer else ""
        return f"{match['field']}{quote}{prefix}{_REDACTED}{quote}"

    return f"{match['bearer'] or ''}{_REDACTED}"


def redact_text(value: str) -> str:
    """Return text with recognized credential values replaced by a marker."""
    if value is None:
        return ""
    return _CREDENTIALS.sub(_mask, str(value))
