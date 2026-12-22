"""Keep typed text and spoken/typed requests out of files SkyHover writes to disk."""

from __future__ import annotations

import re

# A whole line that is a `type` command, with whatever list marker a model puts before it.
_TYPE_LINE_RE = re.compile(r"^(\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?type\b(?:\s+#\d+)?)[\s:]+(.+)$", re.I | re.S)
# A quoted `type` command inside a longer message.
_TYPE_INLINE_RE = re.compile(
    r"""(\btype(?:\s+#\d+)?)\s*:?\s*(?:"(?:[^"\\]|\\.)*(?:"|$)|'(?:[^'\\]|\\.)*(?:'|$))""", re.I | re.S
)


# `set "Email" [Edit] "text"` or `set #4 "text"`: the last quoted part is what was filled in.
_SET_RE = re.compile(
    r"""(\b(?:set|type)\s+(?:#\d+|"(?:[^"\\]|\\.)*")(?:\s*\[\w+\])?(?:\s+\d+)?)\s+"(?:[^"\\]|\\.)*(?:"|$)""", re.I | re.S
)


def hidden(text: str) -> str:
    return f"[{len(text)} chars hidden]"


def redact_command(line: str) -> str:
    """Hide the text of a single command line if it is a `type` command."""
    if _SET_RE.search(line):
        return _SET_RE.sub(r"\1 [text hidden]", line)
    m = _TYPE_LINE_RE.match(line)
    return f"{m.group(1)} [text hidden]" if m else line


def redact_message(message: str) -> str:
    """Hide quoted `type` text anywhere in a log message."""
    return _TYPE_INLINE_RE.sub(r"\1 [text hidden]", _SET_RE.sub(r"\1 [text hidden]", message))
