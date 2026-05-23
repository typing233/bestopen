"""
Semantic GitHub repository search.

All search terms are generated dynamically by the LLM from the user's raw
natural-language request — no hardcoded keywords anywhere.

Pipeline:
  1. LLM reads user query → produces display keywords + GitHub/DDG queries
  2. Three parallel searches (DuckDuckGo + 2× GitHub API)
  3. Merge, deduplicate, score by keyword hit count
"""

import asyncio
import json
import re
from urllib.parse import urlparse

import httpx
import openai

from app.config import settings


# ---------------------------------------------------------------------------
# LLM: understand user intent → search strategy (all dynamic, nothing hardcoded)
# ---------------------------------------------------------------------------

async def build_strategy(query: str) -> dict:
    """
    Ask the LLM to understand the user's intent and produce search inputs.
    Returns:
      {
        "keywords":     ["论文翻译", "paper translation", "PDF translator"],
        "github_query": "paper translation PDF Chinese",
        "ddg_query":    "open source PDF paper translation tool Chinese",
        "topics":       ["translation", "nlp", "pdf"]
      }
    """
    client = openai.AsyncOpenAI(
        base_url=settings.LLM_OPENAI_API_BASE,
        api_key=settings.LLM_API_KEY,
        timeout=12.0,  # don't block longer than this when LLM is slow/down
    )
    prompt = f"""You help find open-source GitHub TOOLS and APPLICATIONS.

User request: "{query}"

Understand the intent (may be Chinese or English). Return ONLY valid JSON:
{{
  "keywords":     ["<short display tag 1>", "<tag 2>", "<tag 3>"],
  "github_query": "<concise English query for GitHub API — specific function words, no 'tool'/'app'/'list'>",
  "ddg_query":    "<natural English phrase for DuckDuckGo site:github.com search>",
  "topics":       ["<github-topic-1>", "<github-topic-2>"]
}}"""

    try:
        r = await client.chat.completions.create(
            model=settings.LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=300,
        )
        raw = r.choices[0].message.content or ""
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            return json.loads(m.group())
    except Exception:
        pass

    # Graceful fallback — still no hardcoded words, just use the raw query
    return {
        "keywords":     [query],
        "github_query": query,
        "ddg_query":    query,
        "topics":       [],
    }


# ---------------------------------------------------------------------------
# Public API used by search.py
# ---------------------------------------------------------------------------

async def extract_keywords(query: str) -> list[str]:
    """Return LLM-generated display keywords for the DB full-text search."""
    strategy = await build_strategy(query)
    return strategy.get("keywords", [query])


async def search_github_repos(keywords: list[str] = None, query: str = "", _strategy: dict | None = None) -> list[dict]:
    """Three-way parallel search; all queries come from the LLM strategy."""
    raw_query = query or " ".join(keywords or [])
    strategy = _strategy if _strategy is not None else await build_strategy(raw_query)

    headers: dict[str, str] = {"Accept": "application/vnd.github.v3+json"}
    if settings.GITHUB_TOKEN:
        headers["Authorization"] = f"token {settings.GITHUB_TOKEN}"

    async with httpx.AsyncClient(timeout=15) as client:
        tasks = [
            _web_github_search(strategy["ddg_query"]),
            _github_api_search(client, headers, strategy["github_query"], sort="best_match"),
        ]
        if strategy.get("topics"):
            topic_q = " ".join(f"topic:{t}" for t in strategy["topics"][:2])
            tasks.append(_github_api_search(client, headers, topic_q, sort="stars"))

        batches = await asyncio.gather(*tasks, return_exceptions=True)

    # Merge, deduplicate (DuckDuckGo results come first — better relevance)
    seen: set[str] = set()
    candidates: list[dict] = []
    for batch in batches:
        if isinstance(batch, list):
            for item in batch:
                if item["full_name"] not in seen:
                    seen.add(item["full_name"])
                    candidates.append(item)

    if not candidates:
        return []

    # Re-rank by how many LLM-generated keywords appear in each repo
    kw_lower = [k.lower() for k in strategy.get("keywords", [])]

    def _score(repo: dict) -> tuple:
        haystack = f"{repo['full_name']} {repo['description']} {' '.join(repo['topics'])}".lower()
        hits = sum(1 for kw in kw_lower if kw in haystack)
        return (-hits, -repo["stars"])

    candidates.sort(key=_score)
    return candidates[:6]


# ---------------------------------------------------------------------------
# Web search → GitHub repo list
# Uses the best available: Google > Bing > Tavily. Silently skips if no key.
# ---------------------------------------------------------------------------

async def _web_github_search(query: str) -> list[dict]:
    """Discover GitHub repos via web search. Tries Google → Bing → Tavily in priority order."""
    if settings.GOOGLE_API_KEY and settings.GOOGLE_CSE_ID:
        results = await _google_github_search(query)
        if results:
            return results

    if settings.BING_API_KEY:
        results = await _bing_github_search(query)
        if results:
            return results

    if settings.TAVILY_API_KEY:
        return await _tavily_github_search(query)

    return []


async def _google_github_search(query: str) -> list[dict]:
    """Search GitHub repos via Google Custom Search API."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                "https://www.googleapis.com/customsearch/v1",
                params={
                    "key": settings.GOOGLE_API_KEY,
                    "cx": settings.GOOGLE_CSE_ID,
                    "q": f"site:github.com {query}",
                    "num": 10,
                },
            )
        if resp.status_code != 200:
            return []
        results = resp.json().get("items", [])
    except Exception:
        return []

    slugs: list[str] = []
    for r in results:
        slug = _extract_github_slug(r.get("link", ""))
        if slug and slug not in slugs:
            slugs.append(slug)

    if not slugs:
        return []

    async with httpx.AsyncClient(timeout=8) as client:
        headers: dict[str, str] = {"Accept": "application/vnd.github.v3+json"}
        if settings.GITHUB_TOKEN:
            headers["Authorization"] = f"token {settings.GITHUB_TOKEN}"
        metas = await asyncio.gather(
            *[_fetch_repo_meta(client, headers, slug) for slug in slugs[:8]],
            return_exceptions=True,
        )

    return [m for m in metas if isinstance(m, dict)]


async def _bing_github_search(query: str) -> list[dict]:
    """Search GitHub repos via Bing Web Search API."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                "https://api.bing.microsoft.com/v7.0/search",
                headers={"Ocp-Apim-Subscription-Key": settings.BING_API_KEY},
                params={
                    "q": f"site:github.com {query}",
                    "count": 10,
                    "mkt": "zh-CN",
                },
            )
        if resp.status_code != 200:
            return []
        results = resp.json().get("webPages", {}).get("value", [])
    except Exception:
        return []

    slugs: list[str] = []
    for r in results:
        slug = _extract_github_slug(r.get("url", ""))
        if slug and slug not in slugs:
            slugs.append(slug)

    if not slugs:
        return []

    async with httpx.AsyncClient(timeout=8) as client:
        headers: dict[str, str] = {"Accept": "application/vnd.github.v3+json"}
        if settings.GITHUB_TOKEN:
            headers["Authorization"] = f"token {settings.GITHUB_TOKEN}"
        metas = await asyncio.gather(
            *[_fetch_repo_meta(client, headers, slug) for slug in slugs[:8]],
            return_exceptions=True,
        )

    return [m for m in metas if isinstance(m, dict)]


async def _tavily_github_search(query: str) -> list[dict]:
    """Discover GitHub repos via Tavily web search. Silently skips if no API key."""
    site_query = f"site:github.com {query}"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": settings.TAVILY_API_KEY,
                    "query": site_query,
                    "max_results": 10,
                    "search_depth": "basic",
                    "include_domains": ["github.com"],
                },
            )
        if resp.status_code != 200:
            return []
        results = resp.json().get("results", [])
    except Exception:
        return []

    slugs: list[str] = []
    for r in results:
        slug = _extract_github_slug(r.get("url", ""))
        if slug and slug not in slugs:
            slugs.append(slug)

    if not slugs:
        return []

    async with httpx.AsyncClient(timeout=8) as client:
        headers: dict[str, str] = {"Accept": "application/vnd.github.v3+json"}
        if settings.GITHUB_TOKEN:
            headers["Authorization"] = f"token {settings.GITHUB_TOKEN}"
        metas = await asyncio.gather(
            *[_fetch_repo_meta(client, headers, slug) for slug in slugs[:8]],
            return_exceptions=True,
        )

    return [m for m in metas if isinstance(m, dict)]


def _extract_github_slug(url: str) -> str | None:
    try:
        p = urlparse(url)
        if "github.com" not in p.netloc:
            return None
        parts = [x for x in p.path.strip("/").split("/") if x]
        if len(parts) >= 2:
            return f"{parts[0]}/{parts[1]}"
    except Exception:
        pass
    return None


async def _fetch_repo_meta(
    client: httpx.AsyncClient,
    headers: dict,
    slug: str,
) -> dict | None:
    try:
        resp = await client.get(
            f"https://api.github.com/repos/{slug}", headers=headers
        )
        if resp.status_code != 200:
            return None
        item = resp.json()
        if item.get("archived") or item.get("stargazers_count", 0) < 10:
            return None
        return _format_repo(item)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# GitHub REST API search
# ---------------------------------------------------------------------------

async def _github_api_search(
    client: httpx.AsyncClient,
    headers: dict,
    query: str,
    sort: str = "best_match",
) -> list[dict]:
    try:
        params: dict = {"q": query, "order": "desc", "per_page": 10}
        if sort != "best_match":
            params["sort"] = sort
        resp = await client.get(
            "https://api.github.com/search/repositories",
            params=params,
            headers=headers,
        )
        if resp.status_code != 200:
            return []
        return [
            _format_repo(item)
            for item in resp.json().get("items", [])
            if not item.get("archived") and item["stargazers_count"] >= 10
        ]
    except Exception:
        return []


def _format_repo(item: dict) -> dict:
    return {
        "full_name":   item["full_name"],
        "name":        item["name"],
        "description": item.get("description") or "",
        "stars":       item["stargazers_count"],
        "url":         item["html_url"],
        "language":    item.get("language") or "unknown",
        "topics":      item.get("topics", [])[:5],
        "updated_at":  item["updated_at"],
    }
