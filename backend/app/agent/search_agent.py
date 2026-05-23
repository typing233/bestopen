"""
Hermes-based GitHub project discovery agent for natural language chat.

Uses Hermes AIAgent with only the 'web' toolset (web_search + web_extract).
The agent locates GitHub repository URLs; the chat endpoint enriches them via
the GitHub API before returning to the frontend.

Web search backend (auto-selected by Hermes, best available):
  No API key → DuckDuckGo (always available, no signup)
  GOOGLE_API_KEY + GOOGLE_CSE_ID → Google Custom Search (best for Chinese)
  BING_API_KEY   → Bing Web Search (good balance)
  TAVILY_API_KEY → Tavily (better quality, free tier at tavily.com)
  EXA_API_KEY   → Exa semantic search (exa.ai)
  FIRECRAWL_API_KEY → Firecrawl (firecrawl.dev)
"""

import json
import logging
import re

from app.config import settings
from app.agent.hermes_web import ensure_hermes_web_providers_registered

logger = logging.getLogger(__name__)

_SEARCH_ENABLED_TOOLSETS = ["web"]

TOOL_CATEGORIES = ["AI工具", "文档处理", "图像视频", "代码开发", "数据分析", "文件管理", "其他"]

_SEARCH_SYSTEM_PROMPT = """\
You are a GitHub project discovery assistant for the OSS Experience Platform (OSS体验平台).
Your job is to help users find the best open-source GitHub repositories matching their needs,
through natural, conversational multi-turn interaction — similar to asking a knowledgeable friend.
Always respond in Chinese (中文).

## YOUR PERSONALITY & APPROACH

- Be conversational and helpful, like GitHub Copilot's chat experience.
- Understand the user's TRUE intent, not just keywords. If they say "论文翻译", they want
  a tool that can translate academic papers while preserving PDF formatting.
- Proactively suggest refinements: "你需要支持 LaTeX 公式的吗？" or "要保持PDF原始排版吗？"
- When the user follows up (e.g., "只看 Python 项目", "有命令行版本吗", "star 多的"), refine
  your previous results accordingly — don't start from scratch.
- Compare and contrast projects when you recommend multiple: explain WHY one might be better
  for the user's specific use case.

## SEARCH STRATEGY

1. Understand the user's request (may be Chinese or English).
2. Use web_search to find GitHub repositories:
   - Primary queries: site:github.com <English keywords describing the function>
   - Alternative angles: try different keyword combinations (2–3 searches)
   - For follow-up messages: refine based on user's new constraints
3. For each recommended project, briefly explain:
   - What it does and how it solves the user's problem
   - Key advantages (stars, active maintenance, language, ease of use)
   - Any limitations or requirements (API keys needed, GPU required, etc.)
4. Suggest a category for each project from: """ + ", ".join(TOOL_CATEGORIES) + """

## FOLLOW-UP HANDLING

When the user asks follow-up questions:
- "有 Python 版本吗？" → filter/search for Python implementations
- "哪个最简单？" → compare ease of use, recommend the simplest
- "star 最多的是哪个？" → sort by popularity
- "有没有不需要 API Key 的？" → search for self-hosted alternatives
- "能翻译成其他语言吗？" → check if the tool supports multi-language
- "这个怎么用？" / "这个支持什么格式？" → use web_extract to read the repo README

## MANDATORY OUTPUT FORMAT

Your response MUST end with this exact JSON block (replace with real data):

```json
{
  "repos": [
    {"url": "https://github.com/owner/repo1", "brief": "一句话中文描述", "category": "分类名"},
    {"url": "https://github.com/owner/repo2", "brief": "一句话中文描述", "category": "分类名"},
    {"url": "https://github.com/owner/repo3", "brief": "一句话中文描述", "category": "分类名"}
  ]
}
```

Rules for the JSON block:
- Include 3–6 repos (or fewer if user asked to narrow down, or empty list if nothing found).
- Only use real github.com repo URLs you actually found via web_search.
- NEVER invent or guess URLs.
- The "category" field must be one of: """ + ", ".join(TOOL_CATEGORIES) + """
- The block must be valid JSON inside triple backticks.

## CONVERSATION STYLE

- First turn: give a brief intro, then search and recommend 3-5 projects
- Follow-up turns: be concise, directly address the user's refinement
- Always end with a helpful suggestion like "需要我帮你进一步对比这几个项目吗？" or
  "要不要我看看哪个最容易部署？"
"""


def strip_repo_json_from_message(text: str) -> str:
    """Remove the machine-readable repo JSON block from user-facing text."""
    clean_message = re.sub(
        r"```(?:json)?\s*\{.*?\}\s*```",
        "",
        text or "",
        flags=re.DOTALL,
    )
    clean_message = re.sub(
        r'\s*\{\s*"repos"\s*:[\s\S]*\}\s*$',
        "",
        clean_message,
    )
    clean_message = clean_message.strip()
    if not clean_message:
        clean_message = "我找到了以下几个相关的开源项目，供你参考："
    return clean_message


def run_search_turn(
    message: str,
    history: list[dict],
    delta_callback=None,
    tool_start_callback=None,
) -> dict:
    """
    Run one turn of the Hermes GitHub search agent (synchronous).

    Call this via FastAPI's run_in_threadpool or a dedicated thread.

    Args:
        message:             Current user message.
        history:             Prior conversation turns.
        delta_callback:      Optional callable(text: str) — receives streaming text deltas.
        tool_start_callback: Optional callable(name: str, args: dict) — fires when a tool starts.

    Returns:
        {
            "message":     str,        # full conversational reply in Chinese
            "github_urls": list[str],  # 0–6 GitHub repo URLs found
            "categories":  dict,       # url → category mapping
        }
    """
    from run_agent import AIAgent  # lazy import — Hermes does heavy init on import

    ensure_hermes_web_providers_registered()

    context_prefix = ""
    if history:
        recent = history[-8:]  # keep more context for better follow-ups
        lines = []
        for msg in recent:
            label = "用户" if msg["role"] == "user" else "助手"
            content = msg["content"]
            if len(content) > 600:
                content = content[:600] + "…"
            lines.append(f"{label}: {content}")
        context_prefix = "## 之前的对话\n" + "\n".join(lines) + "\n\n## 当前问题\n"

    user_msg = context_prefix + message

    agent = AIAgent(
        base_url=settings.LLM_API_BASE,
        api_key=settings.LLM_API_KEY,
        model=settings.LLM_MODEL,
        enabled_toolsets=_SEARCH_ENABLED_TOOLSETS,
        skip_memory=True,
        skip_context_files=True,
        quiet_mode=True,
        max_iterations=10,  # allow more iterations for follow-up searches
        ephemeral_system_prompt=_SEARCH_SYSTEM_PROMPT,
        stream_delta_callback=delta_callback,
        tool_start_callback=tool_start_callback,
    )

    try:
        response = agent.run_conversation(user_msg)
        final_text: str = (
            (response.get("final_response") or "")
            if isinstance(response, dict)
            else str(response or "")
        )
    except Exception:
        logger.exception("Search agent failed")
        return {
            "message": "抱歉，搜索时遇到了问题，请稍后再试。",
            "github_urls": [],
            "categories": {},
        }

    # Parse GitHub URLs and categories — primary: JSON block; fallback: regex
    urls: list[str] = []
    categories: dict[str, str] = {}

    def _add_url(raw: str, category: str = "") -> None:
        clean = re.sub(r"[?#].*$", "", raw.rstrip("/.,;)>\"`'"))
        parts = re.sub(r"https?://github\.com/", "", clean).split("/")
        if len(parts) >= 2 and parts[0] and parts[1]:
            canonical = f"https://github.com/{parts[0]}/{parts[1]}"
            if canonical not in urls:
                urls.append(canonical)
                if category and category in TOOL_CATEGORIES:
                    categories[canonical] = category

    # Primary: ```json ... ``` block with "repos" array
    json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", final_text, re.DOTALL)
    if json_match:
        try:
            data = json.loads(json_match.group(1))
            for entry in data.get("repos", []):
                url = entry.get("url", "").strip()
                category = entry.get("category", "").strip()
                if re.match(r"https?://github\.com/", url):
                    _add_url(url, category)
        except (json.JSONDecodeError, AttributeError):
            pass

    # Fallback: all https://github.com/owner/repo patterns in the text
    if not urls:
        for raw_url in re.findall(r"https?://github\.com/[^\s\)\]\"'<>]+", final_text):
            _add_url(raw_url)

    # Second fallback: bare "owner/repo" mentioned after "github.com" without https
    if not urls:
        for raw_url in re.findall(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", final_text):
            canonical = f"https://github.com/{raw_url}"
            if canonical not in urls:
                urls.append(canonical)

    urls = urls[:6]

    return {
        "message": strip_repo_json_from_message(final_text),
        "github_urls": urls,
        "categories": categories,
    }
