"""Compatibility helpers for Hermes web provider registration.

Registers bundled and custom web search providers into Hermes' provider registry.
Priority (best first): Google > Bing > Firecrawl > Tavily > Exa > SearXNG > Brave > DDGS.
"""

from __future__ import annotations

import logging
from importlib import import_module

logger = logging.getLogger(__name__)

_WEB_PROVIDER_CLASSES = (
    ("plugins.web.firecrawl.provider", "FirecrawlWebSearchProvider"),
    ("plugins.web.parallel.provider", "ParallelWebSearchProvider"),
    ("plugins.web.tavily.provider", "TavilyWebSearchProvider"),
    ("plugins.web.exa.provider", "ExaWebSearchProvider"),
    ("plugins.web.searxng.provider", "SearXNGWebSearchProvider"),
    ("plugins.web.brave_free.provider", "BraveFreeWebSearchProvider"),
    ("plugins.web.ddgs.provider", "DDGSWebSearchProvider"),
)


class GoogleSearchProvider:
    """Google Custom Search JSON API provider for Hermes web_search."""

    name = "google"
    priority = 100  # highest priority when available

    def __init__(self):
        from app.config import settings
        self.api_key = settings.GOOGLE_API_KEY
        self.cse_id = settings.GOOGLE_CSE_ID

    def is_available(self) -> bool:
        return bool(self.api_key and self.cse_id)

    def search(self, query: str, max_results: int = 10) -> list[dict]:
        import httpx

        results = []
        try:
            resp = httpx.get(
                "https://www.googleapis.com/customsearch/v1",
                params={
                    "key": self.api_key,
                    "cx": self.cse_id,
                    "q": query,
                    "num": min(max_results, 10),
                },
                timeout=10.0,
            )
            if resp.status_code == 200:
                for item in resp.json().get("items", []):
                    results.append({
                        "title": item.get("title", ""),
                        "url": item.get("link", ""),
                        "snippet": item.get("snippet", ""),
                    })
        except Exception as e:
            logger.debug("Google search failed: %s", e)
        return results


class BingSearchProvider:
    """Bing Web Search API provider for Hermes web_search."""

    name = "bing"
    priority = 90  # second highest

    def __init__(self):
        from app.config import settings
        self.api_key = settings.BING_API_KEY

    def is_available(self) -> bool:
        return bool(self.api_key)

    def search(self, query: str, max_results: int = 10) -> list[dict]:
        import httpx

        results = []
        try:
            resp = httpx.get(
                "https://api.bing.microsoft.com/v7.0/search",
                headers={"Ocp-Apim-Subscription-Key": self.api_key},
                params={"q": query, "count": min(max_results, 10), "mkt": "zh-CN"},
                timeout=10.0,
            )
            if resp.status_code == 200:
                for item in resp.json().get("webPages", {}).get("value", []):
                    results.append({
                        "title": item.get("name", ""),
                        "url": item.get("url", ""),
                        "snippet": item.get("snippet", ""),
                    })
        except Exception as e:
            logger.debug("Bing search failed: %s", e)
        return results


def ensure_hermes_web_providers_registered() -> None:
    """Register bundled Hermes web providers when plugin manifests are absent.

    Some hermes-agent builds ship the provider modules but omit the
    plugin.yaml files used by the plugin manager's auto-loader. In that case
    web_search/web_extract can see TAVILY_API_KEY but still fail with "No web
    provider configured" because the provider registry is empty.

    Also registers our custom Google/Bing providers with higher priority.
    """
    try:
        from agent.web_search_registry import list_providers, register_provider
    except Exception:
        logger.exception("Hermes web provider registry is unavailable")
        return

    registered = {provider.name for provider in list_providers()}

    # Register custom high-priority providers first
    for ProviderClass in (GoogleSearchProvider, BingSearchProvider):
        try:
            provider = ProviderClass()
            if provider.name not in registered and provider.is_available():
                register_provider(provider)
                registered.add(provider.name)
                logger.info("Registered custom web provider: %s", provider.name)
        except Exception:
            logger.debug("Skipping custom provider %s (not configured)", ProviderClass.name)

    # Register bundled Hermes providers
    for module_name, class_name in _WEB_PROVIDER_CLASSES:
        try:
            provider_cls = getattr(import_module(module_name), class_name)
            provider = provider_cls()
            if provider.name in registered:
                continue
            register_provider(provider)
            registered.add(provider.name)
        except Exception:
            logger.exception(
                "Failed to register Hermes web provider %s.%s",
                module_name,
                class_name,
            )
