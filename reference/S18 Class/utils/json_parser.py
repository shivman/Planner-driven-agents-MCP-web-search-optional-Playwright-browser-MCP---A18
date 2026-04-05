import json
import re
from typing import Any, Optional

from json_repair import repair_json


class JsonParsingError(Exception):
    pass


def _strip_non_json_prefixes(text: str) -> str:
    """Remove common model reasoning wrappers that appear before JSON."""
    t = text.strip()
    # Cerebras / some OSS models
    t = re.sub(r"(?is)```\s*reasoning\s*```[\s\S]*?```\s*```", "", t)
    t = re.sub(r"(?is)<think>[\s\S]*?</think>", "", t)
    t = re.sub(r"(?is)<thinking>[\s\S]*?</thinking>", "", t)
    return t.strip()


def extract_json_object_balanced(text: str) -> Optional[str]:
    """
    First complete `{ ... }` object with brace depth, respecting double-quoted strings.
    Avoids broken extraction when `}` appears inside string values.
    """
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    i = start
    in_string = False
    escape = False
    while i < len(text):
        c = text[i]
        if in_string:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_string = False
        else:
            if c == '"':
                in_string = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
        i += 1
    return None


def extract_json_block_fenced(text: str) -> Optional[str]:
    """Content inside ```json ... ``` or ``` ... ``` if it looks like an object."""
    for pattern in (r"(?is)```json\s*(.*?)\s*```", r"(?is)```\s*(.*?)\s*```"):
        m = re.search(pattern, text)
        if not m:
            continue
        inner = m.group(1).strip()
        if inner.startswith("{"):
            balanced = extract_json_object_balanced(inner)
            if balanced:
                return balanced
            return inner
    return None


def extract_json_block_balanced_legacy(text: str) -> Optional[str]:
    """Largest span from first '{' to last '}' — last resort when strings confuse the smart parser."""
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return None


def validate_required_keys(obj: dict, required_keys: list[str]):
    for key in required_keys:
        if key not in obj:
            raise JsonParsingError(f"Missing required key: {key}")


def _try_decode(raw_json: str, required_keys: list[str] | None = None) -> Any | None:
    if not raw_json or not str(raw_json).strip():
        return None
    raw_json = str(raw_json).strip()
    for candidate in (raw_json, repair_json(raw_json)):
        if not candidate or not str(candidate).strip():
            continue
        s = str(candidate).strip()
        try:
            parsed = json.loads(s)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(parsed, dict) and required_keys:
            try:
                validate_required_keys(parsed, required_keys)
            except JsonParsingError:
                continue
        return parsed
    return None


def parse_llm_json(text: str, required_keys: list[str] | None = None, debug: bool = False) -> Any:
    """
    Parse JSON from LLM output (object or array). Tries fenced blocks, brace-balanced
    extraction, legacy span, then repair on full text.
    """
    if text is None or not str(text).strip():
        raise JsonParsingError("Empty LLM output")
    text = _strip_non_json_prefixes(str(text))
    if not text:
        raise JsonParsingError("Empty LLM output after stripping reasoning blocks")

    candidates: list[tuple[str, str]] = []
    for name, raw in (
        ("fenced", extract_json_block_fenced(text)),
        ("balanced", extract_json_object_balanced(text)),
        ("legacy_balanced", extract_json_block_balanced_legacy(text)),
    ):
        if raw and all(raw != r for _, r in candidates):
            candidates.append((name, raw))

    for name, raw in candidates:
        if debug:
            print(f"[DEBUG] Trying {name} ({len(raw)} chars)...")
        try:
            out = _try_decode(raw, required_keys)
            if out is not None:
                return out
        except JsonParsingError:
            raise

    if debug:
        print("[DEBUG] Trying repair_json on full text...")
    try:
        whole = repair_json(text)
        out = json.loads(whole) if isinstance(whole, str) else whole
        if isinstance(out, dict) and required_keys:
            validate_required_keys(out, required_keys)
        if out is not None:
            return out
    except (json.JSONDecodeError, TypeError, JsonParsingError, Exception):
        if debug:
            print("[DEBUG] Full-text repair failed.")

    raise JsonParsingError("All attempts to parse JSON from LLM output failed.")
