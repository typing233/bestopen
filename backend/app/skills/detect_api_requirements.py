import json
import os
import re
import subprocess
from pathlib import Path

from app.skills.base import BaseSkill

KNOWN_API_SERVICES = {
    "openai": {
        "env_key": "OPENAI_API_KEY",
        "display_name": "OpenAI API Key",
        "description": "用于调用 GPT 模型",
        "get_url": "https://platform.openai.com/api-keys",
        "placeholder": "sk-...",
        "free_tier": False,
    },
    "anthropic": {
        "env_key": "ANTHROPIC_API_KEY",
        "display_name": "Anthropic API Key",
        "description": "用于调用 Claude 模型",
        "get_url": "https://console.anthropic.com/settings/keys",
        "placeholder": "sk-ant-...",
        "free_tier": False,
    },
    "deepl": {
        "env_key": "DEEPL_API_KEY",
        "display_name": "DeepL API Key",
        "description": "用于翻译，免费额度每月50万字符",
        "get_url": "https://www.deepl.com/pro-api",
        "free_tier": True,
    },
    "huggingface": {
        "env_key": "HUGGINGFACE_TOKEN",
        "display_name": "HuggingFace Token",
        "description": "用于访问 HuggingFace 模型",
        "get_url": "https://huggingface.co/settings/tokens",
        "free_tier": True,
    },
    "replicate": {
        "env_key": "REPLICATE_API_TOKEN",
        "display_name": "Replicate API Token",
        "description": "用于调用 Replicate 上的模型",
        "get_url": "https://replicate.com/account/api-tokens",
        "free_tier": False,
    },
    "google": {
        "env_key": "GOOGLE_API_KEY",
        "display_name": "Google API Key",
        "description": "用于调用 Google AI 服务",
        "get_url": "https://aistudio.google.com/app/apikey",
        "free_tier": True,
    },
}


class DetectApiRequirementsSkill(BaseSkill):
    def run(self, repo_path: str) -> dict:
        self.publish_step("detect_requirements")
        self.log("Scanning for required API keys...")

        raw_keys: set[str] = set()

        # 1. Parse .env.example / .env.template / .env.sample
        for env_file in [".env.example", ".env.template", ".env.sample", ".env.default"]:
            fp = Path(repo_path) / env_file
            if fp.exists():
                for line in fp.read_text(errors="ignore").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        key = line.split("=")[0].strip()
                        if key:
                            raw_keys.add(key)

        # 2. Grep source code for env var names
        try:
            result = subprocess.run(
                ["grep", "-r", "--include=*.py", "--include=*.js", "--include=*.ts",
                 "-hE", r"os\.getenv\(['\"]([A-Z_]+)['\"]\)|os\.environ\.get\(['\"]([A-Z_]+)['\"]\)|process\.env\.([A-Z_]+)",
                 repo_path],
                capture_output=True, text=True, timeout=30,
            )
            for match in re.finditer(r"(?:os\.getenv|os\.environ\.get|process\.env)[.\[('\"]+([A-Z_]{4,})", result.stdout):
                raw_keys.add(match.group(1))
        except Exception:
            pass

        # 3. Quick check requirements.txt for known API-requiring libraries
        req_fp = Path(repo_path) / "requirements.txt"
        if req_fp.exists():
            req_text = req_fp.read_text(errors="ignore").lower()
            for lib_name, meta in KNOWN_API_SERVICES.items():
                if lib_name in req_text:
                    raw_keys.add(meta["env_key"])

        if not raw_keys:
            self.log("No API key requirements detected.")
            return {"required_configs": []}

        self.log(f"Raw env keys found: {sorted(raw_keys)}. Calling LLM to enrich...")

        # 4. Read README snippet for context
        readme_snippet = ""
        for readme_name in ["README.md", "readme.md", "README.rst"]:
            fp = Path(repo_path) / readme_name
            if fp.exists():
                readme_snippet = fp.read_text(errors="ignore")[:2000]
                break

        prompt = f"""Given these environment variable names found in a project, determine which ones are API keys or secrets that users need to provide.

Environment variables found: {json.dumps(sorted(raw_keys))}

README snippet:
{readme_snippet[:1500]}

Return a JSON array. Include ONLY keys that users must configure (API keys, tokens, secrets).
Exclude: DATABASE_URL, PORT, HOST, DEBUG, NODE_ENV, LOG_LEVEL, and similar config vars.

[
  {{
    "env_key": "OPENAI_API_KEY",
    "display_name": "OpenAI API Key",
    "description": "用于调用 GPT 模型进行文本处理",
    "get_url": "https://platform.openai.com/api-keys",
    "placeholder": "sk-...",
    "required": true,
    "free_tier": false
  }}
]

Return ONLY the JSON array, no explanation."""

        raw = self.call_llm(prompt, max_tokens=2048)
        json_match = re.search(r'\[.*\]', raw, re.DOTALL)
        if not json_match:
            self.log("LLM returned no API requirements.", level="warning")
            return {"required_configs": []}

        configs = json.loads(json_match.group())

        # Fill in known metadata from our lookup table
        for cfg in configs:
            env_key_lower = cfg.get("env_key", "").lower()
            for lib_name, meta in KNOWN_API_SERVICES.items():
                if lib_name in env_key_lower or meta["env_key"] == cfg.get("env_key"):
                    cfg.setdefault("get_url", meta.get("get_url"))
                    cfg.setdefault("free_tier", meta.get("free_tier", False))
                    break

        self.log(f"Detected {len(configs)} API key requirement(s).")
        return {"required_configs": configs}
