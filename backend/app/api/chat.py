"""
Chat API — natural language GitHub project discovery via Hermes search agent.

POST /api/chat/message  — non-streaming JSON response (legacy)
POST /api/chat/stream   — SSE streaming response

SSE event types:
  {"type": "status",   "text": "..."}    search activity (tool calls)
  {"type": "token",    "text": "..."}    streamed LLM text
  {"type": "message",  "text": "..."}    final cleaned assistant text
  {"type": "projects", "projects": [...]} GitHub repos (after enrichment)
  {"type": "done",     "session_id": "..."} stream end marker
  {"type": "error",    "text": "..."}    unrecoverable error

Conversation history is stored in Redis (key chat:<session_id>:history, TTL 1 h).
"""

import asyncio
import json
import logging
import queue as sync_queue
import re
import threading
import time
import uuid

import httpx
import redis as redis_sync
from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.agent.search_agent import run_search_turn, strip_repo_json_from_message
from app.config import settings

router = APIRouter()
logger = logging.getLogger(__name__)

_HISTORY_TTL = 3600
_MAX_TURNS = 8
_STREAM_DONE = object()  # sentinel to signal end of token stream
_AGENT_INACTIVITY_SECS = 60   # give up if no event received for this long (hung LLM)
_AGENT_MAX_SECS = 180         # hard ceiling regardless of activity (3 minutes)
_FALLBACK_TIMEOUT_SECS = 20   # max wait for the GitHub direct-search fallback


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

class ChatMessageRequest(BaseModel):
    message: str
    session_id: str = ""


# ---------------------------------------------------------------------------
# Session history (sync helpers used from threads or async via run_in_threadpool)
# ---------------------------------------------------------------------------

def _load_history(r: redis_sync.Redis, session_id: str) -> list[dict]:
    raw = r.get(f"chat:{session_id}:history")
    if not raw:
        return []
    try:
        return json.loads(raw)
    except Exception:
        return []


def _save_history(r: redis_sync.Redis, session_id: str, history: list[dict]) -> None:
    if len(history) > _MAX_TURNS * 2:
        history = history[-(_MAX_TURNS * 2):]
    r.setex(f"chat:{session_id}:history", _HISTORY_TTL, json.dumps(history))


# ---------------------------------------------------------------------------
# GitHub repo enrichment (async)
# ---------------------------------------------------------------------------

def _extract_slug(url: str) -> str | None:
    m = re.match(r"https?://github\.com/([^/\s]+/[^/\s?#]+)", url)
    if m:
        parts = m.group(1).rstrip("/").split("/")
        if len(parts) == 2:
            return "/".join(parts)
    return None


async def _enrich_repo(url: str, category_hint: str = "") -> dict | None:
    slug = _extract_slug(url)
    if not slug:
        return None
    headers: dict[str, str] = {"Accept": "application/vnd.github.v3+json"}
    if settings.GITHUB_TOKEN:
        headers["Authorization"] = f"token {settings.GITHUB_TOKEN}"
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            resp = await client.get(f"https://api.github.com/repos/{slug}", headers=headers)
        if resp.status_code != 200:
            return None
        item = resp.json()
        if item.get("archived"):
            return None
        return {
            "full_name": item["full_name"],
            "name": item["name"],
            "url": item["html_url"],
            "description": item.get("description") or "",
            "stars": item["stargazers_count"],
            "language": item.get("language") or "unknown",
            "topics": item.get("topics", [])[:5],
            "updated_at": item["updated_at"],
            "category": category_hint,
        }
    except Exception as exc:
        logger.debug("GitHub API failed for %s: %s", slug, exc)
        return None


async def _enrich_all(urls: list[str], categories: dict[str, str] | None = None) -> list[dict]:
    if not urls:
        return []
    cats = categories or {}
    results = await asyncio.gather(
        *[_enrich_repo(u, cats.get(u, "")) for u in urls],
        return_exceptions=True,
    )
    return [r for r in results if isinstance(r, dict)]


# ---------------------------------------------------------------------------
# SSE helpers
# ---------------------------------------------------------------------------

def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


class _RepoJsonStreamFilter:
    """Suppress the trailing machine-readable repo JSON during SSE streaming."""

    _HOLD_BACK_CHARS = 96
    _FENCED_REPOS_RE = re.compile(
        r'\s*```\s*(?:json)?\s*\{\s*"repos"\s*:',
        re.IGNORECASE | re.DOTALL,
    )
    _UNFENCED_REPOS_RE = re.compile(
        r'\s*\{\s*"repos"\s*:',
        re.IGNORECASE | re.DOTALL,
    )

    def __init__(self) -> None:
        self._pending = ""
        self._suppressing = False

    def feed(self, text: str) -> str:
        if self._suppressing or not text:
            return ""

        self._pending += text
        start = self._repo_json_start()
        if start is not None:
            visible = self._pending[:start]
            self._pending = ""
            self._suppressing = True
            return visible

        if len(self._pending) <= self._HOLD_BACK_CHARS:
            return ""

        visible = self._pending[:-self._HOLD_BACK_CHARS]
        self._pending = self._pending[-self._HOLD_BACK_CHARS:]
        return visible

    def flush(self) -> str:
        if self._suppressing:
            self._pending = ""
            return ""

        visible = self._pending
        self._pending = ""
        return visible

    def _repo_json_start(self) -> int | None:
        matches = [
            match.start()
            for pattern in (self._FENCED_REPOS_RE, self._UNFENCED_REPOS_RE)
            if (match := pattern.search(self._pending))
        ]
        return min(matches) if matches else None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/message")
async def chat_message(req: ChatMessageRequest):
    """Non-streaming JSON endpoint (kept for compatibility)."""
    session_id = req.session_id or str(uuid.uuid4())
    r = redis_sync.from_url(settings.REDIS_URL, decode_responses=True)
    try:
        history = _load_history(r, session_id)
        result = await run_in_threadpool(run_search_turn, req.message, history)
        projects = await _enrich_all(result["github_urls"], result.get("categories"))
        history.append({"role": "user", "content": req.message})
        history.append({"role": "assistant", "content": result["message"]})
        _save_history(r, session_id, history)
        return {"session_id": session_id, "message": result["message"], "projects": projects}
    finally:
        r.close()


@router.post("/stream")
async def chat_stream(req: ChatMessageRequest):
    """
    SSE streaming endpoint — streams tokens as Hermes generates them, then sends
    enriched project cards once the agent has finished.
    """
    session_id = req.session_id or str(uuid.uuid4())
    r = redis_sync.from_url(settings.REDIS_URL, decode_responses=True)
    history = _load_history(r, session_id)
    r.close()

    # Thread-safe queue bridging the sync Hermes callbacks to the async generator
    token_q: sync_queue.Queue = sync_queue.Queue()
    accumulated: list[str] = []  # collect full text for history + URL extraction
    result_holder: list[dict | None] = [None]
    stream_filter = _RepoJsonStreamFilter()

    def on_delta(text: str | None) -> None:
        if text:
            accumulated.append(text)
            visible = stream_filter.feed(text)
            if visible:
                token_q.put(("token", visible))
        else:
            # None means streaming is starting — use as heartbeat to keep
            # the inactivity timer alive while the LLM is thinking before
            # it emits the first real token.
            token_q.put(("heartbeat", ""))

    def on_tool_start(name: str | None, args) -> None:
        if name == "web_search":
            query = ""
            if isinstance(args, dict):
                query = args.get("query", "")
            elif isinstance(args, str):
                query = args
            label = f"正在搜索: {query[:60]}…" if query else "正在搜索 GitHub…"
            token_q.put(("status", label))
        elif name == "web_extract":
            token_q.put(("status", "正在读取页面内容…"))

    def run_thread() -> None:
        try:
            result = run_search_turn(
                req.message,
                history,
                delta_callback=on_delta,
                tool_start_callback=on_tool_start,
            )
            result_holder[0] = result
        except Exception as exc:
            logger.exception("Stream agent thread failed")
            err_msg = str(exc)
            # Surface LLM service errors as readable Chinese messages
            if "503" in err_msg or "service_unavailable" in err_msg.lower() or "too busy" in err_msg.lower():
                user_err = "AI 服务繁忙，请稍后再试"
            elif "timeout" in err_msg.lower() or "timed out" in err_msg.lower():
                user_err = "AI 搜索超时，请稍后再试"
            elif "401" in err_msg or "unauthorized" in err_msg.lower():
                user_err = "AI API 密钥无效，请联系管理员"
            else:
                user_err = "搜索出错，请稍后再试"
            token_q.put(("error_msg", user_err))
            result_holder[0] = {"message": "", "github_urls": []}
        finally:
            tail = stream_filter.flush()
            if tail:
                token_q.put(("token", tail))
            token_q.put(_STREAM_DONE)

    thread = threading.Thread(target=run_thread, daemon=True)
    thread.start()

    async def generate():
        loop = asyncio.get_event_loop()
        start = time.monotonic()
        last_activity = time.monotonic()

        # Stream tokens until the agent finishes or a timeout is triggered.
        # Two independent guards:
        #   inactivity: no event received for _AGENT_INACTIVITY_SECS → LLM is hung
        #   wall clock:  total time exceeds _AGENT_MAX_SECS → runaway protection
        timed_out = False
        while True:
            now = time.monotonic()
            if now - last_activity > _AGENT_INACTIVITY_SECS:
                logger.warning("Chat agent inactivity timeout after %.1fs", now - start)
                timed_out = True
                break
            if now - start > _AGENT_MAX_SECS:
                logger.warning("Chat agent hard timeout after %.1fs", now - start)
                timed_out = True
                break

            try:
                item = await loop.run_in_executor(
                    None,
                    lambda: token_q.get(timeout=3.0),
                )
            except sync_queue.Empty:
                continue  # no event yet — recheck timeouts on next iteration

            last_activity = time.monotonic()  # reset inactivity clock on any event

            if item is _STREAM_DONE:
                break
            kind, text = item
            if kind == "heartbeat":
                continue  # keep inactivity clock alive, nothing to send to client
            if kind == "error_msg":
                yield _sse({"type": "error", "text": text})
                yield _sse({"type": "done", "session_id": session_id})
                return
            yield _sse({"type": kind, "text": text})

        if timed_out:
            # Fallback: use direct GitHub search, bypassing the LLM strategy call
            # so we don't wait for the (slow/unavailable) LLM a second time.
            try:
                yield _sse({"type": "status", "text": "AI 助手繁忙，正在直接搜索 GitHub…"})
                from app.core.github_search import search_github_repos
                # Pass a ready-made strategy so build_strategy() is skipped
                bypass_strategy = {
                    "keywords": req.message.split()[:4],
                    "github_query": req.message,
                    "ddg_query": req.message,
                    "topics": [],
                }
                fallback_results = await asyncio.wait_for(
                    search_github_repos(query=req.message, _strategy=bypass_strategy),
                    timeout=_FALLBACK_TIMEOUT_SECS,
                )
                if fallback_results:
                    yield _sse({"type": "token", "text": "AI 服务暂时繁忙，以下为 GitHub 直接搜索结果供参考："})
                    yield _sse({"type": "projects", "projects": fallback_results})
                else:
                    yield _sse({"type": "error", "text": "AI 服务暂时不可用，搜索结果为空，请稍后再试"})
            except Exception:
                yield _sse({"type": "error", "text": "AI 搜索超时，请稍后再试（服务繁忙）"})
            yield _sse({"type": "done", "session_id": session_id})
            return

        # Agent done — enrich GitHub repos and send project cards
        result = result_holder[0] or {"message": "", "github_urls": [], "categories": {}}

        # Use accumulated streamed text as the message if the agent didn't stream
        # (some model configs batch output rather than streaming token-by-token)
        full_message = strip_repo_json_from_message(result["message"] or "".join(accumulated))

        if full_message:
            yield _sse({"type": "message", "text": full_message})

        projects = await _enrich_all(result["github_urls"], result.get("categories"))
        if projects:
            yield _sse({"type": "projects", "projects": projects})

        # Persist history
        r2 = redis_sync.from_url(settings.REDIS_URL, decode_responses=True)
        try:
            hist = _load_history(r2, session_id)
            hist.append({"role": "user", "content": req.message})
            hist.append({"role": "assistant", "content": full_message})
            _save_history(r2, session_id, hist)
        finally:
            r2.close()

        yield _sse({"type": "done", "session_id": session_id})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # disable nginx proxy buffering for SSE
        },
    )
