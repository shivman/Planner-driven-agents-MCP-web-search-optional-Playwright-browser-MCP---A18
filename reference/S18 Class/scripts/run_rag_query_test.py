#!/usr/bin/env python3
"""
Non-interactive end-to-end check for the canonical RAG web + bullets query.

Usage (from S18 Class directory):
  uv run python scripts/run_rag_query_test.py
  uv run python scripts/run_rag_query_test.py --all    # RAG + concise math query
  uv run python scripts/run_rag_query_test.py --local  # no LLM: sanitizer + URL filter

For Cursor: run that command in the terminal; the script prints a short verdict
and the extracted final answer so you do not need to paste full MCP logs.

Requires: .env with working LLM + MCP (same as main.py).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_QUERY = (
    "Search the web for what RAG means in LLM applications, then summarize in "
    "three bullet points with one source URL each."
)

DEFAULT_MATH_QUERY = (
    "What is the square root of 144? Respond with one number on the first line "
    "and one short sentence on the second line. No Python code."
)


def _count_markdown_bullets(text: str) -> int:
    n = 0
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("- ") or s.startswith("* "):
            n += 1
    return n


def _https_urls(text: str) -> list[str]:
    return re.findall(r"https://[^\s\)\]>'\"]+", text)


def _check_answer(text: str | None) -> tuple[bool, list[str]]:
    """Return (all_hard_pass, messages)."""
    msgs: list[str] = []
    if not text or not text.strip():
        return False, ["FAIL: No final answer text extracted from graph."]

    urls = _https_urls(text)
    bullets = _count_markdown_bullets(text)

    hard_ok = True
    if bullets < 3:
        hard_ok = False
        msgs.append(f"FAIL: Expected at least 3 markdown bullets (`- `), found {bullets}.")
    else:
        msgs.append(f"OK: {bullets} markdown bullet line(s).")

    if len(urls) < 3:
        hard_ok = False
        msgs.append(f"FAIL: Expected at least 3 https:// URLs in answer, found {len(urls)}.")
    else:
        msgs.append(f"OK: {len(urls)} https:// substring(s).")

    hosts = []
    for u in urls:
        try:
            hosts.append(urlparse(u).netloc.lower())
        except Exception:
            pass
    distinct_hosts = sorted(set(hosts))
    if len(distinct_hosts) < 2 and len(urls) >= 3:
        msgs.append(
            "WARN: Three URLs but fewer than 2 distinct hosts — likely repeated source "
            "(acceptable only if retrieval had a single URL)."
        )
    elif len(distinct_hosts) >= 2:
        msgs.append(f"OK: {len(distinct_hosts)} distinct host(s): {', '.join(distinct_hosts[:5])}")

    if re.search(r"\[\d+\]\(https?://", text):
        msgs.append("WARN: Uses [n](https://...) reference links; prefer visible https:// URLs.")

    if "duckduckgo.com/y.js" in text or "bing.com/aclick" in text.lower():
        msgs.append("WARN: Tracking/ad URL leaked into final answer.")

    if "_next/image" in text or "image?url=" in text:
        hard_ok = False
        msgs.append("FAIL: Answer cites image-CDN URLs (_next/image or image?url=) — not valid article sources.")

    return hard_ok, msgs


def _check_math_concise(text: str | None) -> tuple[bool, list[str]]:
    msgs: list[str] = []
    if not text or not text.strip():
        return False, ["MATH FAIL: No final answer text."]
    low = text.lower()
    if "let me think" in low:
        return False, ["MATH FAIL: Boilerplate 'let me think' in answer."]
    if "import math" in low or "math.sqrt" in low or "def " in low:
        msgs.append("MATH WARN: Looks like Python code leaked into answer.")
    if not re.search(r"\b12\b", text):
        return False, ["MATH FAIL: Expected numeric result 12 for sqrt(144)."]
    msgs.append("MATH OK: Contains 12.")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) > 10:
        msgs.append(f"MATH WARN: Many lines ({len(lines)}); expected ~2.")
    return True, msgs


def _run_local_checks() -> int:
    """Deterministic checks (no API keys)."""
    os.chdir(PROJECT_ROOT)
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    from agentLoop.citation_sanitize import sanitize_nested_strings
    from mcp_servers.tools.switch_search_method import _url_is_low_signal_for_text_search

    bad = (
        "See https://learn.example.com/_next/image?url=https%3A%2F%2Fx and "
        "ok https://example.org/page"
    )
    cleaned = sanitize_nested_strings({"nested": {"t": bad}})["nested"]["t"]
    if "_next/image" in cleaned or "image?url=" in cleaned.lower():
        print("LOCAL FAIL: citation_sanitize did not strip bad URL fragment.")
        return 1
    if "example.org/page" not in cleaned:
        print("LOCAL FAIL: citation_sanitize removed good URL.")
        return 1
    print("LOCAL OK: citation_sanitize")

    assert _url_is_low_signal_for_text_search("https://x.com/?msclkid=1")
    assert not _url_is_low_signal_for_text_search("https://en.wikipedia.org/wiki/RAG")
    print("LOCAL OK: search URL low-signal filter")
    return 0


async def _run_e2e(query: str) -> tuple[str | None, object]:
    os.chdir(PROJECT_ROOT)
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    from dotenv import load_dotenv

    load_dotenv()

    import yaml
    from agentLoop.flow import AgentLoop4
    from agentLoop.output_analyzer import extract_final_answer_text
    from mcp_servers.multiMCP import MultiMCP

    config_path = PROJECT_ROOT / "config" / "mcp_server_config.yaml"
    if not config_path.exists():
        print(f"ERROR: Missing {config_path}", file=sys.stderr)
        raise SystemExit(2)

    with open(config_path, "r") as f:
        cfg = yaml.safe_load(f)
    server_configs = cfg.get("mcp_servers", [])

    multi_mcp = MultiMCP(server_configs)
    await multi_mcp.initialize()
    try:
        agent_loop = AgentLoop4(multi_mcp)
        context = await agent_loop.run(query, [], [])
        answer = extract_final_answer_text(context)
    finally:
        await multi_mcp.shutdown()
    return answer, context


async def _run() -> int:
    suite = os.environ.get("AGENT_TEST_SUITE", "rag").lower().strip()
    run_all = suite in ("all", "full", "extended")

    query = os.environ.get("AGENT_TEST_QUERY", DEFAULT_QUERY)
    answer, _ctx = await _run_e2e(query)

    ok, msgs = _check_answer(answer)

    print("\n" + "=" * 60)
    print("RAG bullet query — automated check")
    print("=" * 60)
    for m in msgs:
        print(m)
    print("-" * 60)
    print("FINAL_ANSWER_TEXT:")
    print(answer if answer else "(none)")
    print("=" * 60)
    print("RESULT:", "PASS" if ok else "FAIL")

    exit_code = 0 if ok else 1

    if run_all:
        mq = os.environ.get("AGENT_TEST_MATH_QUERY", DEFAULT_MATH_QUERY)
        math_ans, _ = await _run_e2e(mq)
        mok, mmsgs = _check_math_concise(math_ans)
        print("\n" + "=" * 60)
        print("Math concise query — automated check")
        print("=" * 60)
        for m in mmsgs:
            print(m)
        print("-" * 60)
        print("FINAL_ANSWER_TEXT:")
        print(math_ans if math_ans else "(none)")
        print("=" * 60)
        print("MATH_RESULT:", "PASS" if mok else "FAIL")
        if not mok:
            exit_code = 1

    return exit_code


def main() -> None:
    parser = argparse.ArgumentParser(description="RAG / agent smoke tests")
    parser.add_argument(
        "--local",
        action="store_true",
        help="Run only deterministic checks (citation sanitizer, URL filter).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="After RAG test, run concise sqrt(144) check (extra LLM+MCP cost).",
    )
    args = parser.parse_args()
    if args.local:
        raise SystemExit(_run_local_checks())
    if args.all:
        os.environ["AGENT_TEST_SUITE"] = "all"
    try:
        code = asyncio.run(_run())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        code = 130
    raise SystemExit(code)


if __name__ == "__main__":
    main()
