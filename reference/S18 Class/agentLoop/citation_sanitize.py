"""Strip non-citable image/CDN URLs from agent string outputs (post-formatter safety net)."""

from __future__ import annotations

import re
from typing import Any

_BAD_SUBSTRINGS = (
    "_next/image",
    "image?url=",
    "/_next/image",
)


def _strip_bad_https_spans(text: str) -> str:
    if not text:
        return text
    low_full = text.lower()
    if not any(b in low_full for b in _BAD_SUBSTRINGS):
        return text

    def repl(m: re.Match[str]) -> str:
        span = m.group(0)
        low = span.lower()
        if any(b in low for b in _BAD_SUBSTRINGS):
            return ""
        return span

    out = re.sub(r"https?://[^\s\)\]\}'\"<>]+", repl, text, flags=re.IGNORECASE)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip() if isinstance(out, str) else out


def sanitize_nested_strings(obj: Any) -> Any:
    """Recursively sanitize string leaves in dict/list structures."""
    if isinstance(obj, dict):
        return {k: sanitize_nested_strings(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_nested_strings(v) for v in obj]
    if isinstance(obj, str):
        return _strip_bad_https_spans(obj)
    return obj


def sanitize_step_output(agent: str | None, output: Any) -> Any:
    """Apply sanitization to Thinker/Formatter JSON outputs only."""
    if agent not in ("ThinkerAgent", "FormatterAgent"):
        return output
    if not isinstance(output, dict):
        return output
    return sanitize_nested_strings(output)
