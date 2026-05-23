import re
from pathlib import Path

from app.skills.base import BaseSkill

TENCENT_PIP = "http://mirrors.tencentyun.com/pypi/simple"
TENCENT_NPM = "https://mirrors.tencentyun.com/npm"

CMD_MAP = {
    "streamlit":  '["streamlit", "run", "{entrypoint}", "--server.address", "0.0.0.0", "--server.port", "{port}"]',
    "gradio":     '["python", "{entrypoint}"]',
    "fastapi":    '["uvicorn", "{entrypoint_module}:app", "--host", "0.0.0.0", "--port", "{port}"]',
    "flask":      '["python", "{entrypoint}"]',
    "express":    '["node", "{entrypoint}"]',
}


class GenerateDockerfileSkill(BaseSkill):
    def run(self, context: dict) -> dict:
        self.publish_step("generate_dockerfile")
        strategy = context.get("deploy_strategy", "gradio")
        entrypoint = context.get("entrypoint", "app.py")
        port = str(context.get("suggested_port", 8080))
        repo_path = context.get("repo_path", "")

        self.log(f"Generating Dockerfile for strategy={strategy}, entrypoint={entrypoint}, port={port}")

        entrypoint_module = entrypoint.replace("/", ".").removesuffix(".py")
        cmd = CMD_MAP.get(strategy, f'["python", "{entrypoint}"]')
        cmd = cmd.format(entrypoint=entrypoint, entrypoint_module=entrypoint_module, port=port)

        # Read README for installation instructions
        readme_content = ""
        for readme_name in ["README.md", "readme.md", "README.rst", "README.txt"]:
            readme_path = Path(repo_path) / readme_name
            if readme_path.exists():
                readme_content = readme_path.read_text(errors="ignore")[:4000]
                break

        # Read the primary dependency file
        dep_info = ""
        for dep_file in ["requirements.txt", "pyproject.toml", "setup.py", "setup.cfg"]:
            dep_path = Path(repo_path) / dep_file
            if dep_path.exists():
                dep_info = f"{dep_file}:\n{dep_path.read_text(errors='ignore')[:2000]}"
                break

        file_list = context.get("file_list", [])[:60]

        is_node = strategy in ("nextjs", "express")

        if is_node:
            mandatory = (
                f"- Base image: node:24-alpine\n"
                f"- WORKDIR /app\n"
                f"- RUN adduser -D -u 1000 appuser && chown -R appuser /app\n"
                f"- USER 1000\n"
                f"- EXPOSE {port}\n"
                f"- CMD {cmd}\n"
                f"- Use npm registry: {TENCENT_NPM}"
            )
        else:
            mandatory = (
                f"- Base image: python:3.12-slim\n"
                f"- WORKDIR /app\n"
                f"- RUN useradd -m -u 1000 appuser && chown -R appuser /app\n"
                f"- USER 1000\n"
                f"- EXPOSE {port}\n"
                f"- CMD {cmd}\n"
                f"- Use Tencent pip mirror: pip install ... -i {TENCENT_PIP} --trusted-host mirrors.tencentyun.com"
            )

        gradio_env = "\n- ENV GRADIO_SERVER_NAME=0.0.0.0" if strategy == "gradio" else ""

        prompt = f"""Write a complete, working Dockerfile to run this {strategy} project in Docker.

README (follow the installation instructions here):
{readme_content or "(no README found)"}

Dependency file:
{dep_info or "(none found)"}

File structure:
{chr(10).join(file_list)}

MANDATORY constraints — do not change these:
{mandatory}{gradio_env}

IMPORTANT — correct Debian package names for python:3.12-slim (Debian trixie/bookworm):
- OpenGL: use 'libgl1' NOT 'libgl1-mesa-glx' (that package was removed)
- glib: use 'libglib2.0-0t64' NOT 'libglib2.0-0'
- Only add system apt packages that are genuinely required by the project

Return ONLY the complete Dockerfile, no explanation, no markdown fences."""

        dockerfile = self.call_llm(prompt, max_tokens=2048)

        # Strip markdown fences if LLM wrapped the output
        dockerfile = re.sub(r'^```[a-zA-Z]*\n?', '', dockerfile.strip(), flags=re.MULTILINE)
        dockerfile = re.sub(r'\n?```$', '', dockerfile.strip(), flags=re.MULTILINE)
        dockerfile = dockerfile.strip()

        if repo_path:
            dockerfile_path = Path(repo_path) / "Dockerfile"
            dockerfile_path.write_text(dockerfile)
            self.log(f"Dockerfile written to {dockerfile_path}")

        return {"dockerfile": dockerfile, "container_port": int(port)}
