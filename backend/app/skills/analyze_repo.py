import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from app.skills.base import BaseSkill


HEURISTICS = {
    "streamlit":  {"project_type": "web_ui",    "deploy_strategy": "streamlit", "suggested_port": 8501},
    "gradio":     {"project_type": "web_ui",    "deploy_strategy": "gradio",    "suggested_port": 7860},
    "flask":      {"project_type": "web_ui",    "deploy_strategy": "flask",     "suggested_port": 5000},
    "fastapi":    {"project_type": "web_ui",    "deploy_strategy": "fastapi",   "suggested_port": 8000},
    "django":     {"project_type": "web_ui",    "deploy_strategy": "flask",     "suggested_port": 8000},
    "uvicorn":    {"project_type": "web_ui",    "deploy_strategy": "fastapi",   "suggested_port": 8000},
    "next":       {"project_type": "web_ui",    "deploy_strategy": "nextjs",    "suggested_port": 3000},
    "express":    {"project_type": "web_ui",    "deploy_strategy": "express",   "suggested_port": 3000},
    "click":      {"project_type": "cli",       "deploy_strategy": "ttyd",      "suggested_port": 7681},
    "typer":      {"project_type": "cli",       "deploy_strategy": "ttyd",      "suggested_port": 7681},
    "tkinter":    {"project_type": "desktop",   "deploy_strategy": "novnc",     "suggested_port": 6080},
    "PyQt":       {"project_type": "desktop",   "deploy_strategy": "novnc",     "suggested_port": 6080},
}

KEY_FILES = [
    "README.md", "readme.md", "README.rst",
    "requirements.txt", "requirements-dev.txt",
    "package.json", "pyproject.toml", "setup.py", "setup.cfg",
    "Makefile", "docker-compose.yml", "docker-compose.yaml",
    "app.py", "main.py", "run.py", "server.py",
    "index.js", "index.ts", "src/index.js", "src/index.ts",
]


class AnalyzeRepoSkill(BaseSkill):
    def run(self, github_url: str) -> dict:
        self.publish_step("clone_and_analyze")
        repo_path = f"/tmp/repos/{self.job_id}"

        self.log(f"Cloning {github_url} ...")
        shutil.rmtree(repo_path, ignore_errors=True)
        result = subprocess.run(
            ["git", "clone", "--depth", "1", "--single-branch", github_url, repo_path],
            capture_output=True, text=True, timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError(f"git clone failed: {result.stderr[:500]}")
        self.log(f"Cloned to {repo_path}")

        # Collect file tree (depth <= 3)
        file_list = []
        for root, dirs, files in os.walk(repo_path):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "node_modules" and d != "__pycache__"]
            depth = root.replace(repo_path, "").count(os.sep)
            if depth > 3:
                dirs.clear()
                continue
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), repo_path)
                file_list.append(rel)

        # Apply heuristics before calling LLM
        req_file = Path(repo_path) / "requirements.txt"
        pkg_file = Path(repo_path) / "package.json"
        heuristic_result: dict | None = None

        if req_file.exists():
            req_text = req_file.read_text(errors="ignore").lower()
            for pkg, meta in HEURISTICS.items():
                if pkg.lower() in req_text:
                    heuristic_result = meta
                    break

        if not heuristic_result and pkg_file.exists():
            try:
                pkg_data = json.loads(pkg_file.read_text(errors="ignore"))
                deps = {**pkg_data.get("dependencies", {}), **pkg_data.get("devDependencies", {})}
                for pkg, meta in HEURISTICS.items():
                    if pkg.lower() in {k.lower() for k in deps}:
                        heuristic_result = meta
                        break
            except Exception:
                pass

        # Check if only notebooks → python_lib
        py_files = [f for f in file_list if f.endswith(".py")]
        nb_files = [f for f in file_list if f.endswith(".ipynb")]
        if not py_files and nb_files and not heuristic_result:
            heuristic_result = {"project_type": "python_lib", "deploy_strategy": "python_lib", "suggested_port": 7860}

        # Read key files for LLM context
        file_contents = {}
        for kf in KEY_FILES:
            fp = Path(repo_path) / kf
            if fp.exists() and fp.is_file():
                try:
                    content = fp.read_text(errors="ignore")[:3000]
                    file_contents[kf] = content
                except Exception:
                    pass
            if len(file_contents) >= 8:
                break

        self.log(f"Read {len(file_contents)} key files. Calling LLM for analysis...")

        heuristic_hint = f"\n\nHeuristic pre-analysis: {json.dumps(heuristic_result)}" if heuristic_result else ""

        prompt = f"""Analyze this GitHub repository and return deployment metadata as JSON.

Repository URL: {github_url}

File tree (first 200 files):
{chr(10).join(file_list[:200])}

Key file contents:
{json.dumps(file_contents, ensure_ascii=False, indent=2)[:8000]}
{heuristic_hint}

Return ONLY valid JSON with these exact fields:
{{
  "project_type": "web_ui|cli|python_lib|desktop|unsupported",
  "deploy_strategy": "streamlit|gradio|fastapi|flask|nextjs|express|ttyd|python_lib|novnc|direct",
  "main_language": "python|javascript|typescript|other",
  "framework": "name of main framework",
  "entrypoint": "relative/path/to/main/file.py",
  "suggested_port": 8501,
  "description": "One paragraph description of what this tool does",
  "name": "short-slug-name",
  "category": "AI工具|文档处理|图像视频|代码开发|数据分析|文件管理|其他",
  "suggested_commands": {{"quickstart": "python main.py --help"}}
}}

If the project cannot be deployed (pure algorithm lib, mobile app, browser extension, server middleware), set project_type to "unsupported"."""

        raw = self.call_llm(prompt, max_tokens=1024)

        # Extract JSON from response
        json_match = re.search(r'\{.*\}', raw, re.DOTALL)
        if not json_match:
            raise RuntimeError(f"LLM did not return valid JSON: {raw[:300]}")

        meta = json.loads(json_match.group())
        meta["repo_path"] = repo_path
        meta["file_list"] = file_list[:200]

        self.log(f"Analysis complete: type={meta.get('project_type')}, strategy={meta.get('deploy_strategy')}, port={meta.get('suggested_port')}")
        return meta
