import base64
import random
import asyncio
import httpx
from typing import List
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
import urllib.parse
from playwright.async_api import async_playwright
import os
import platform

try:
    from tavily import AsyncTavilyClient
    _TAVILY_AVAILABLE = True
except ImportError:
    _TAVILY_AVAILABLE = False

SEARCH_ENGINES = [
    "duck_http",
    "duck_playwright",
    "bing_playwright",
    "yahoo_playwright",
    "ecosia_playwright",
    "mojeek_playwright"
]

class RateLimiter:
    def __init__(self, cooldown_seconds=2):
        self.cooldown = timedelta(seconds=cooldown_seconds)
        self.last_called = {}

    async def acquire(self, key: str):
        now = datetime.now()
        last = self.last_called.get(key)
        if last and (now - last) < self.cooldown:
            wait = (self.cooldown - (now - last)).total_seconds()
            print(f"Rate limiting {key}, sleeping for {wait:.1f}s")
            await asyncio.sleep(wait)
        self.last_called[key] = now

rate_limiter = RateLimiter(cooldown_seconds=2)


def _decode_bing_u_param(raw: str) -> str | None:
    """Decode Bing `u=` payload (base64 URL, sometimes with aN prefix) to a usable https URL."""
    if not raw:
        return None
    body = raw[2:] if len(raw) >= 2 and raw[0] == "a" and raw[1].isdigit() else raw
    pad = (-len(body)) % 4
    if pad:
        body += "=" * pad
    for dec in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            decoded = dec(body.encode("ascii", errors="ignore")).decode("utf-8", errors="replace")
            unq = urllib.parse.unquote(decoded)
            for cand in (unq, decoded):
                if cand.startswith("http://") or cand.startswith("https://"):
                    return cand
        except Exception:
            continue
    return None


def resolve_search_redirect_url(href: str) -> str:
    """
    Expand tracking links to the real destination:
    - Bing /ck/ and /aclick/ (u= is often base64 of URL)
    - DuckDuckGo y.js sponsored links (u3= often points at Bing aclick, then real site)
    """
    if not href or not href.startswith("http"):
        return href
    low = href.lower()

    if "duckduckgo.com" in low and "y.js" in href:
        try:
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            u3_list = qs.get("u3") or []
            if u3_list:
                inner = urllib.parse.unquote(u3_list[0])
                if inner.startswith("http"):
                    return resolve_search_redirect_url(inner)
        except Exception:
            pass
        return href

    if "bing.com/ck/" in low or "bing.com/aclick" in low:
        try:
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            u_vals = qs.get("u") or []
            if not u_vals:
                return href
            out = _decode_bing_u_param(u_vals[0])
            if out:
                return out
        except Exception:
            pass
    return href


def _url_is_low_signal_for_text_search(url: str) -> bool:
    """Drop obvious ad/tracking and known spam domains; keep organic results."""
    if not url:
        return True
    low = url.lower()
    if "msclkid=" in low:
        return True
    if "duckduckgo.com" in low and "y.js" in low:
        return True
    if "bing.com/aclick" in low or "bing.com/ck/" in low:
        return True
    if "oneclearwinner" in low or "shopping.yahoo.com" in low:
        return True
    if "/aclick?" in low and "bing.com" in low:
        return True
    return False


def get_random_headers():
    user_agents = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_4) AppleWebKit/537.36 Chrome/113.0.5672.92 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_2) AppleWebKit/605.1.15 Version/16.3 Safari/605.1.15",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0",
        "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:122.0) Gecko/20100101 Firefox/122.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
        "Mozilla/5.0 (Linux; Android 13; Pixel 6) AppleWebKit/537.36 Chrome/117.0.5938.132 Mobile Safari/537.36",
        "Mozilla/5.0 (Linux; Android 13; SAMSUNG SM-G998B) AppleWebKit/537.36 Chrome/92.0.4515.159 Mobile Safari/537.36 SamsungBrowser/15.0",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile Safari/604.1",
        "Mozilla/5.0 (iPad; CPU OS 16_6 like Mac OS X) AppleWebKit/605.1.15 Version/16.6 Mobile Safari/604.1"
    ]
    return {"User-Agent": random.choice(user_agents)}

async def use_duckduckgo_http(query: str) -> List[str]:
    await rate_limiter.acquire("duck_http")
    url = "https://html.duckduckgo.com/html"
    headers = get_random_headers()
    data = {"q": query}

    async with httpx.AsyncClient() as client:
        r = await client.post(url, data=data, headers=headers, timeout=30.0)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        links = []

        for a in soup.select("a.result__a"):
            href = a.get("href", "")
            if not href:
                continue
            if "uddg=" in href:
                parts = href.split("uddg=")
                if len(parts) > 1:
                    href = urllib.parse.unquote(parts[1].split("&")[0])
            href = resolve_search_redirect_url(href)
            if "duckduckgo.com" in href.lower() and "y.js" in href:
                continue
            if href.startswith("http") and not _url_is_low_signal_for_text_search(href) and href not in links:
                links.append(href)

        if not links:
            print("[duck_http] No links found in results")

        return links

async def use_playwright_search(query: str, engine: str) -> List[str]:
    await rate_limiter.acquire(engine)
    urls = []
    async with async_playwright() as p:
        # Detect server environment via SSH
        is_server = os.getenv('SSH_CLIENT') is not None or os.getenv('SSH_TTY') is not None
        headless_mode = is_server

        browser = await p.chromium.launch(headless=headless_mode)
        page = await browser.new_page()

        try:
            engine_url_map = {
                "duck_playwright": "https://html.duckduckgo.com/html",
                "bing_playwright": "https://www.bing.com/search",
                "yahoo_playwright": "https://search.yahoo.com/search",
                "ecosia_playwright": "https://www.ecosia.org/search",
                "mojeek_playwright": "https://www.mojeek.com/search"
            }

            search_url = f"{engine_url_map[engine]}?q={query.replace(' ', '+')}"
            print(f"🔗 Navigating to {search_url}")
            await page.goto(search_url)
            await asyncio.sleep(3)

            if engine == "duck_playwright":
                await page.wait_for_selector("a.result__a", timeout=10000)
                results = await page.query_selector_all("a.result__a")

            elif engine == "bing_playwright":
                results = await page.query_selector_all("li.b_algo h2 a")

            elif engine == "yahoo_playwright":
                results = await page.query_selector_all("div.compTitle h3.title a")

            elif engine == "ecosia_playwright":
                await page.wait_for_selector("a.result__link", timeout=10000)
                results = await page.query_selector_all("a.result__link")

            elif engine == "mojeek_playwright":
                await page.wait_for_selector("a.title", timeout=10000)
                results = await page.query_selector_all("a.title")

            else:
                print("Unknown engine")
                return []

            if not results:
                print(f"[{engine}] No URLs found — possibly blocked or CAPTCHA.")
                print("Please solve CAPTCHA or wait for results. We'll retry in 20 seconds...")
                await asyncio.sleep(5)
                # Retry logic
                if engine == "duck_playwright":
                    results = await page.query_selector_all("a.result__a")
                elif engine == "bing_playwright":
                    results = await page.query_selector_all("li.b_algo h2 a")
                elif engine == "yahoo_playwright":
                    results = await page.query_selector_all("div.compTitle h3.title a")
                elif engine == "ecosia_playwright":
                    results = await page.query_selector_all("a.result__link")
                elif engine == "mojeek_playwright":
                    results = await page.query_selector_all("div.result_title a")

            for r in results:
                try:
                    href = await r.get_attribute("href")
                    if not href:
                        continue
                    if "uddg=" in href:
                        parts = href.split("uddg=")
                        if len(parts) > 1:
                            href = urllib.parse.unquote(parts[1].split("&")[0])
                    href = resolve_search_redirect_url(href)
                    if (
                        href.startswith("http")
                        and not _url_is_low_signal_for_text_search(href)
                        and href not in urls
                    ):
                        urls.append(href)
                except Exception as e:
                    print(f"Skipped a bad link: {e}")
        except Exception as e:
            print(f"Error while processing {engine}: {e}")
        finally:
            await browser.close()

    if not urls:
        print(f"Still no URLs found for {engine} after retry.")

    return urls

async def use_tavily_search(query: str, max_results: int = 5) -> List[str]:
    """Search using Tavily API. Returns a list of result URLs."""
    client = AsyncTavilyClient()
    response = await client.search(
        query=query,
        max_results=max_results,
        search_depth="basic",
    )
    urls = []
    for result in response.get("results", []):
        url = result.get("url", "")
        if url and url.startswith("http") and url not in urls:
            urls.append(url)
    return urls


async def smart_search(query: str, limit: int = 5) -> List[str]:
    # If TAVILY_API_KEY is set and tavily-python is installed, try Tavily first.
    tavily_key = os.getenv("TAVILY_API_KEY")
    if tavily_key and _TAVILY_AVAILABLE:
        try:
            print("Trying engine: tavily")
            results = await use_tavily_search(query, max_results=limit)
            if results:
                return results[:limit]
            print("No results from tavily. Falling back to scraping engines...")
        except Exception as e:
            print(f"Engine tavily failed: {e}. Falling back to scraping engines...")

    # Try lightweight DDG HTTP first (direct result URLs). Shuffle other engines only as fallback.
    rest = [e for e in SEARCH_ENGINES if e != "duck_http"]
    random.shuffle(rest)
    ordered = ["duck_http"] + rest

    for engine in ordered:
        print(f"Trying engine: {engine}")
        try:
            if engine == "duck_http":
                results = await use_duckduckgo_http(query)
            else:
                results = await use_playwright_search(query, engine)
            if results:
                seen: list[str] = []
                for u in results:
                    ru = resolve_search_redirect_url(u)
                    if (
                        ru.startswith("http")
                        and not _url_is_low_signal_for_text_search(ru)
                        and ru not in seen
                    ):
                        seen.append(ru)
                    if len(seen) >= limit:
                        break
                return seen
            else:
                print(f"No results from {engine}. Trying next...")
        except Exception as e:
            print(f"Engine {engine} failed: {e}. Trying next...")

    print("All search engines failed.")
    return []

if __name__ == "__main__":
    query = "Model Context Protocol"
    results = asyncio.run(smart_search(query))
    print("\n[URLs]:")
    for url in results:
        print("-", url)
