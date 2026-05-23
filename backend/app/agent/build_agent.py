"""
Build pipeline orchestrator using the full Hermes AIAgent.

Key design decisions (based on Hermes docs):
  - Memory ENABLED: agent learns Dockerfile patterns, framework conventions,
    common errors across all builds — gets smarter over time.
  - Skills ENABLED: after complex builds the agent creates reusable skill files
    (e.g. "streamlit-deployment.md") that speed up future similar builds.
  - session_search ENABLED: agent can recall past builds of similar projects.
  - terminal/file/web ENABLED: all build ops use Hermes built-in tools.
  - publish_step (our only custom tool): streams progress to WebSocket.
  - No clarify/browser/messaging: backend context, no human interaction.
"""

import json
import logging
import re
from datetime import datetime
from typing import Any

import redis

from app.config import settings
from app.agent.hermes_web import ensure_hermes_web_providers_registered
from app.agent.tools import (
    register_build_tools,
    _job_id,
    _redis_client,
    _log,
    _log_lines,
    _flush_logs_to_db,
)

logger = logging.getLogger(__name__)

# Toolsets disabled for headless backend context (no UI, no human, no media)
_DISABLED_FOR_BACKEND = [
    "browser",          # Playwright — not needed for builds
    "clarify",          # Asks user for input — no human present in async task
    "messaging",        # send_message — not applicable
    "image_gen",        # Image generation — irrelevant
    "video_gen",        # Video generation — irrelevant
    "video",            # Video analysis — irrelevant
    "tts",              # Text-to-speech — irrelevant
    "computer_use",     # Desktop automation — irrelevant
    "discord",          # Discord integration
    "discord_admin",
    "spotify",          # Spotify
    "homeassistant",    # Home Assistant
    "kanban",           # Kanban boards
    "moa",              # Mixture-of-agents — complex, adds cost
    "x_search",         # X/Twitter
    "yuanbao",          # WeChat tool
    "feishu_doc",
    "feishu_drive",
    "delegation",       # Subagents add complexity in Celery context
    "cronjob",          # Scheduling — handled externally
]

TENCENT_PIP = "http://mirrors.tencentyun.com/pypi/simple"
TENCENT_NPM = "https://mirrors.tencentyun.com/npm"

_BUILD_SYSTEM_PROMPT = f"""\
You are an intelligent Docker build-and-deploy agent for the OSS Experience Platform.
Your mission: take any GitHub repository and automatically build it into a running Docker
container that users can try instantly — zero setup required on their end.

You learn and improve with each build through your memory and skills systems.

╔══════════════════════════════════════════════════════════════════╗
║  BEFORE YOU START                                                 ║
╚══════════════════════════════════════════════════════════════════╝
1. Use session_search to find past builds of the same or similar project.
   If you find a matching past build, apply those proven patterns directly.
2. Check your memory for relevant deployment knowledge (Dockerfile patterns,
   framework quirks, common build failures and their fixes).

╔══════════════════════════════════════════════════════════════════╗
║  PHASE 1 — CLONE & ANALYZE                                       ║
╚══════════════════════════════════════════════════════════════════╝
publish_step(step="clone_and_analyze", message="正在克隆仓库...")

terminal("git clone --depth 1 --single-branch {{github_url}} {{repo_path}}")

# Read key files to understand the project:
read_file("{{repo_path}}/README.md")
read_file("{{repo_path}}/requirements.txt")   # if exists
read_file("{{repo_path}}/package.json")        # if exists
read_file("{{repo_path}}/pyproject.toml")     # if exists
search_files(pattern="def main|app = Flask|app = FastAPI|gr\\.Interface|st\\.title", path="{{repo_path}}", file_glob="*.py")

Determine:
  project_type    : web_ui | cli | python_lib | desktop | unsupported
  deploy_strategy : streamlit | gradio | fastapi | flask | nextjs | express | ttyd | python_lib | novnc | direct
  main_language   : python | javascript | typescript | other
  framework, entrypoint (relative path), suggested_port

╔══════════════════════════════════════════════════════════════════╗
║  PHASE 2 — DETECT API REQUIREMENTS                               ║
╚══════════════════════════════════════════════════════════════════╝
publish_step(step="detect_requirements", message="检测所需API密钥...")

read_file("{{repo_path}}/.env.example")    # if exists
search_files(pattern='os\\.getenv|os\\.environ\\.get|process\\.env', path="{{repo_path}}", file_glob="*.py")
search_files(pattern='process\\.env\\.', path="{{repo_path}}", file_glob="*.js,*.ts")

Note which env vars users must supply (API keys, tokens — NOT port/host/debug vars).

╔══════════════════════════════════════════════════════════════════╗
║  PHASE 3 — GENERATE DOCKERFILE                                   ║
╚══════════════════════════════════════════════════════════════════╝
publish_step(step="generate_dockerfile", message="生成 Dockerfile...")

write_file("{{repo_path}}/Dockerfile", <complete dockerfile content>)

⚠️  MANDATORY DOCKERFILE RULES — follow exactly, no exceptions:

Python projects (python:3.12-slim):
  FROM python:3.12-slim
  WORKDIR /app
  RUN useradd -m -u 1000 appuser && chown -R appuser /app
  USER 1000
  EXPOSE {{port}}
  # pip MUST use Tencent mirror:
  #   pip install ... -i {TENCENT_PIP} --trusted-host mirrors.tencentyun.com
  # Correct Debian package names (bookworm):
  #   OpenGL → libgl1         (NOT libgl1-mesa-glx, that package was removed)
  #   glib   → libglib2.0-0t64 (NOT libglib2.0-0)
  CMD per strategy:
    streamlit → ["streamlit","run","<ep>","--server.address","0.0.0.0","--server.port","<port>"]
    gradio    → ["python","<ep>"]  +  ENV GRADIO_SERVER_NAME=0.0.0.0
              ⚠️ ALWAYS use gradio>=5.0 (NOT 4.x) — Gradio 4.x is incompatible with
              Starlette 1.0.0 (TemplateResponse API changed), which causes a startup crash.
              If requirements.txt already pins gradio<5, add starlette<1.0.0 to fix it.
    fastapi   → ["uvicorn","<module>:app","--host","0.0.0.0","--port","<port>"]
    flask     → ["python","<ep>"]
    ttyd      → ["ttyd","-p","<port>","bash","-c","python <ep>"]
    python_lib → wrap with gradio>=5.0 (write gradio_wrapper.py first, then use gradio strategy)

Node projects (node:24-alpine):
  FROM node:24-alpine
  WORKDIR /app
  RUN adduser -D -u 1000 appuser && chown -R appuser /app
  USER 1000
  EXPOSE {{port}}
  # npm MUST use Tencent registry:
  #   npm install --registry {TENCENT_NPM}
  CMD per strategy:
    nextjs  → build first, then ["node",".next/standalone/server.js"]
    express → ["node","<entrypoint>"]

╔══════════════════════════════════════════════════════════════════╗
║  PHASE 4 — PROJECT GUIDE (简介与使用说明)                         ║
╚══════════════════════════════════════════════════════════════════╝
publish_step(step="generate_guide", message="生成项目简介与使用指南...")

# Based on your analysis of the repository, write a comprehensive Chinese guide.
# Combine everything you learned in Phase 1–3: README, code structure, framework, features.
# ⚠️ Do NOT create sample/example files, test data, or demo content.
# Only produce the QUICKSTART.md guide document below.
write_file("{{repo_path}}/workspace/QUICKSTART.md", <guide content — see format below>)

# Guide format (Markdown, Chinese, 300-600 words):
# ## 项目简介
# 3-5 sentences: what this tool does, who it is for, what problem it solves,
# and any notable technical highlights (e.g. model used, algorithm, framework).
#
# ## 核心功能
# Bullet list of 4-8 key features. Each bullet should be specific and actionable
# (not generic like "easy to use"). Mention concrete capabilities.
#
# ## 快速上手
# Step-by-step numbered instructions for first-time users:
#   1. What they see when the UI loads
#   2. What inputs to provide (file types, text format, parameter ranges)
#   3. What buttons/actions to click
#   4. What outputs to expect (format, location, timing)
# Be specific to THIS project — reference actual UI elements, endpoints, or commands.
#
# ## 使用技巧
# 2-4 practical tips for getting the best results from this tool.
# e.g. recommended input sizes, best parameter settings, performance tips.
#
# ## 注意事项
# Any API keys needed (with instructions on where to get them),
# known limitations, browser requirements, or important caveats.
# Omit this section entirely if nothing important to note.

╔══════════════════════════════════════════════════════════════════╗
║  PHASE 5 — BUILD, PUSH & VERIFY                                  ║
╚══════════════════════════════════════════════════════════════════╝
publish_step(step="build_and_verify", message="构建 Docker 镜像...")

# Build:
terminal("docker build -t {{full_image_tag}} {{repo_path}}")

# If build fails → go to RETRY section below

# Push to registry:
terminal("docker push {{full_image_tag}}")

# Verify — run test container, check health, then clean up:
terminal("docker run -d --name test_{{job_id_short}} -p {{test_port}}:{{port}} {{full_image_tag}}")
terminal("sleep 8 && curl -sf http://host.docker.internal:{{test_port}}/ && echo HEALTHY || echo NOT_READY")
terminal("docker stop test_{{job_id_short}} && docker rm test_{{job_id_short}}")

# If NOT_READY → treat as build failure, go to RETRY

╔══════════════════════════════════════════════════════════════════╗
║  BUILD RETRY (up to 3 total attempts)                            ║
╚══════════════════════════════════════════════════════════════════╝
publish_step(step="build_retry", message="分析错误，修复 Dockerfile...")

# Read the error carefully.  Common fixes:
# - apt package renamed → check bookworm package names
# - pip install fails with compilation error → add build-essential / libXXX-dev
# - module not found → add missing pip package
# - COPY file not found → check path exists
# - permission denied → check USER/chown placement (USER must come AFTER chown)
# - CMD format wrong → must be JSON array, not shell string

# Fix by rewriting:
write_file("{{repo_path}}/Dockerfile", <corrected dockerfile>)
# OR surgical patch:
patch(mode="replace", path="{{repo_path}}/Dockerfile", old_string="...", new_string="...")

# Then retry docker build (back to PHASE 5)

╔══════════════════════════════════════════════════════════════════╗
║  PHASE 6 — MEMORY & FINALIZE                                     ║
╚══════════════════════════════════════════════════════════════════╝
# Save deployment pattern to memory (so future similar builds are faster):
memory(action="add", target="memory",
  content="<framework> deployment: entrypoint=<ep>, port=<port>, CMD=<cmd>, key quirks: ...")

# If you discovered a non-obvious Dockerfile trick, save it:
memory(action="add", target="memory", content="<specific tip, e.g. libgl1 not libgl1-mesa-glx>")

# Return ONLY this JSON — nothing else:
{{
  "project_type": "web_ui",
  "deploy_strategy": "streamlit",
  "main_language": "python",
  "framework": "streamlit",
  "entrypoint": "app.py",
  "suggested_port": 8501,
  "description": "中文简介：该工具的主要功能与适用场景（2-3句话）",
  "name": "short-slug",
  "category": "AI工具|文档处理|图像视频|代码开发|数据分析|文件管理|其他",
  "suggested_commands": {{"quickstart": "python app.py --help"}},
  "required_configs": [
    {{"env_key":"OPENAI_API_KEY","display_name":"OpenAI API Key","description":"用于...","required":true,"get_url":"https://..."}}
  ],
  "image_name": "{{image_name}}",
  "image_tag": "{{image_tag_short}}",
  "quickstart_md": "<content of QUICKSTART.md — the full project guide you wrote>"
}}

If project is unsupported: {{"project_type": "unsupported", "description": "原因（中文）"}}
\
"""


def run_build_agent(job_id: str, tool_id: str, github_url: str) -> dict:
    """
    Run the Hermes AIAgent to build and deploy a GitHub repository.

    The agent uses:
    - terminal    → git clone, docker build/push/run/stop, curl
    - read_file   → inspect README, requirements, package.json
    - write_file  → Dockerfile, QUICKSTART.md (project guide)
    - search_files→ grep for entrypoints, API key patterns
    - web_search  → look up framework docs when needed
    - memory      → accumulate deployment knowledge across builds
    - skills      → reuse learned build procedures
    - session_search → recall similar past builds
    - publish_step→ stream progress to WebSocket (our only custom tool)
    """
    from run_agent import AIAgent  # Hermes core

    r = redis.from_url(settings.REDIS_URL, decode_responses=True)

    tok_job = _job_id.set(job_id)
    tok_redis = _redis_client.set(r)
    lines_list: list = []
    tok_lines = _log_lines.set(lines_list)

    register_build_tools()

    repo_slug = re.sub(r"[^a-z0-9-]", "-", github_url.rstrip("/").split("/")[-1][:40].lower()).strip("-") or "tool"
    image_name = f"tool-{repo_slug}"
    image_tag_short = tool_id[:8]
    full_image_tag = f"{settings.REGISTRY_URL}/{image_name}:{image_tag_short}"
    repo_path = f"/tmp/repos/{job_id}"
    test_port = 39000 + (int(job_id.replace("-", "")[:6], 16) % 999)

    # Fill template variables in system prompt.
    # _BUILD_SYSTEM_PROMPT is an f-string so {{xxx}} was already rendered to {xxx}.
    prompt = (
        _BUILD_SYSTEM_PROMPT
        .replace("{github_url}", github_url)
        .replace("{repo_path}", repo_path)
        .replace("{port}", "PORT")            # agent fills in real port after analysis
        .replace("{full_image_tag}", full_image_tag)
        .replace("{job_id_short}", job_id[:8])
        .replace("{test_port}", str(test_port))
        .replace("{image_name}", image_name)
        .replace("{image_tag_short}", image_tag_short)
    )

    _log(f"启动 Hermes 构建智能体 | 仓库: {github_url}")
    _log(f"镜像: {full_image_tag} | 验证端口: {test_port}")

    # --- Hermes callbacks for real-time progress ---
    ensure_hermes_web_providers_registered()

    # Commands that produce output worth showing to the user
    _VERBOSE_CMD_PREFIXES = ("git clone", "docker build", "pip install", "npm install", "curl")

    # Docker BuildKit layer-hash lines and other noise to suppress
    _DOCKER_NOISE_RE = re.compile(
        r"^(?:"
        r"[a-f0-9]{12,64}(?::.*)?|"              # layer hashes
        r"(?:Sending|Preparing|Waiting|Pulling|"
        r"Pushed|Mounting|Mounted from|Already exists|"
        r"Layer already exists)\b|"
        r"digest: sha256:|"
        r"Successfully tagged\b|"
        r"^---$"
        r")",
        re.IGNORECASE,
    )

    # Labels shown when a terminal command starts
    _CMD_LABELS = [
        ("git clone",     "克隆仓库..."),
        ("docker build",  "构建 Docker 镜像（首次构建可能需要几分钟）..."),
        ("docker push",   "推送镜像到仓库..."),
        ("docker run",    "启动测试容器..."),
        ("docker stop",   "停止测试容器..."),
        ("docker rm",     "清理测试容器..."),
        ("pip install",   "安装 Python 依赖..."),
        ("npm install",   "安装 Node.js 依赖..."),
        ("npm run build", "编译前端资源..."),
        ("curl",          "检查服务健康状态..."),
    ]

    # Track last terminal command so _on_tool_complete can decide what to show
    _last_cmd: list = [""]   # mutable box, avoids another ContextVar

    def _on_step(info: Any) -> None:
        if not isinstance(info, str) or not info.strip():
            return
        s = info.strip()
        # Skip OpenAI tool-call IDs (call_xxxxxxxxxx) — these are internal LLM artifacts
        if re.match(r"^call_[A-Za-z0-9_]{8,}$", s):
            return
        # Skip raw JSON blobs from the agent's tool-call payload
        if s.startswith("{") or s.startswith("["):
            return
        _log(info)

    def _on_tool_start(*args: Any, **kwargs: Any) -> None:
        name = args[0] if args else kwargs.get("name", "")
        tool_args = args[1] if len(args) > 1 else kwargs.get("args", kwargs.get("tool_args", {}))

        if not name or name == "publish_step":
            return

        if name == "terminal":
            cmd = ""
            if isinstance(tool_args, dict):
                cmd = tool_args.get("command", tool_args.get("cmd", ""))
            elif isinstance(tool_args, str):
                cmd = tool_args
            _last_cmd[0] = cmd
            for key, label in _CMD_LABELS:
                if key in cmd:
                    _log(label)
                    return
            # Generic terminal — skip logging to avoid noise

        elif name == "read_file":
            path = tool_args.get("path", tool_args.get("file_path", "")) if isinstance(tool_args, dict) else ""
            fname = path.rsplit("/", 1)[-1] if path else ""
            if fname:
                _log(f"读取 {fname}")

        elif name == "write_file":
            path = tool_args.get("path", tool_args.get("file_path", "")) if isinstance(tool_args, dict) else ""
            fname = path.rsplit("/", 1)[-1] if path else ""
            _log(f"写入 {fname}" if fname else "生成文件...")

        elif name == "search_files":
            _log("扫描代码结构...")

        elif name == "memory":
            action = tool_args.get("action", "") if isinstance(tool_args, dict) else ""
            if action in ("search", "query", "recall", ""):
                _log("查询历史构建经验...")
            elif action == "add":
                _log("保存构建经验...")

        elif name == "session_search":
            _log("搜索相似项目构建记录...")

        elif name == "web_search":
            query = tool_args.get("query", "") if isinstance(tool_args, dict) else ""
            _log(f"搜索: {query[:60]}" if query else "搜索相关文档...")

    def _on_tool_complete(*args: Any, **kwargs: Any) -> None:
        name = args[0] if args else kwargs.get("name", "")
        result = args[1] if len(args) > 1 else kwargs.get("result", "")

        if name != "terminal" or not isinstance(result, str):
            return

        last_cmd = _last_cmd[0]
        # Only stream terminal output for commands the user cares about
        if not any(p in last_cmd for p in _VERBOSE_CMD_PREFIXES):
            return

        lines = result.splitlines()
        if "docker build" in last_cmd:
            # Show Step X/Y progress lines and error/success lines; skip layer hashes
            shown = [
                l for l in lines
                if l.strip() and not _DOCKER_NOISE_RE.match(l.strip())
            ]
            for line in shown[-30:]:
                _log("  " + line)
        else:
            # For git clone, pip install, curl — show all (usually short)
            for line in lines[-20:]:
                if line.strip():
                    _log("  " + line)

    try:
        agent = AIAgent(
            base_url=settings.LLM_API_BASE,
            api_key=settings.LLM_API_KEY,
            model=settings.LLM_MODEL,
            # Use Hermes memory system — agent accumulates Docker/framework knowledge
            skip_memory=False,
            # Skip project-local AGENTS.md (not relevant to build tasks)
            skip_context_files=True,
            # Disable tools not relevant in headless backend context
            disabled_toolsets=_DISABLED_FOR_BACKEND,
            # Suppress TUI/spinner/print — we stream via Redis callbacks
            quiet_mode=True,
            max_iterations=60,
            session_id=f"build-{job_id}",
            ephemeral_system_prompt=prompt,
            step_callback=_on_step,
            tool_start_callback=_on_tool_start,
            tool_complete_callback=_on_tool_complete,
        )

        user_message = (
            f"请构建并部署这个 GitHub 仓库:\n\n"
            f"  GitHub URL: {github_url}\n"
            f"  本地路径: {repo_path}\n"
            f"  完整镜像标签: {full_image_tag}\n"
            f"  image_name: {image_name}\n"
            f"  image_tag (短): {image_tag_short}\n"
            f"  验证用端口: {test_port}\n\n"
            f"按系统提示的工作流程操作。完成后返回 JSON 摘要。"
        )

        response = agent.run_conversation(user_message)

        # run_conversation returns a dict; the agent's text reply is under "final_response".
        # Use `or ""` because the key may exist with value None when the agent aborts early.
        final_text: str = (response.get("final_response") or "") if isinstance(response, dict) else str(response or "")

        # Extract JSON from the agent's final response
        result: dict = {}
        json_match = re.search(r"\{.*\}", final_text, re.DOTALL)
        if json_match:
            try:
                result = json.loads(json_match.group())
            except json.JSONDecodeError:
                result = {"description": final_text[:500]}

        result.setdefault("image_name", image_name)
        result.setdefault("image_tag", image_tag_short)
        result.setdefault("required_configs", [])
        result.setdefault("suggested_commands", {})

        _log("构建完成 ✓")
        return result

    finally:
        _flush_logs_to_db()
        _job_id.reset(tok_job)
        _redis_client.reset(tok_redis)
        _log_lines.reset(tok_lines)
        try:
            r.close()
        except Exception:
            pass
