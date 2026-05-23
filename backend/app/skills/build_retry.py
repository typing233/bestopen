import re
from pathlib import Path

from app.skills.base import BaseSkill


class BuildRetrySkill(BaseSkill):
    def run(self, context: dict, error_log: str) -> dict:
        self.publish_step("build_retry")
        current_dockerfile = context.get("dockerfile", "")
        repo_path = context.get("repo_path", "")

        self.log("Analyzing build failure and attempting auto-fix...")

        # Take last 80 lines of error log to stay within context window
        error_lines = error_log.strip().split("\n")
        trimmed_error = "\n".join(error_lines[-80:])

        prompt = f"""A Docker image build failed. Fix the Dockerfile.

ERROR LOG (last 80 lines):
{trimmed_error}

CURRENT DOCKERFILE:
{current_dockerfile}

Common fixes to apply:
1. Package not found → fix package name or add apt-get install for system dep
2. pip install fails with compilation error → add build-essential or libXXX-dev
3. Module not found → add missing pip package
4. Permission denied → check USER/chown placement
5. COPY file not found → check file path exists in context
6. Port already in use → this is a test environment issue, ignore
7. Python/pip version mismatch → update base image version

RULES:
- Keep USER 1000 and all security lines exactly as-is
- Keep Tencent mirror settings exactly as-is
- Do NOT change the EXPOSE or CMD lines
- Make MINIMAL changes to fix the specific error

Return ONLY the complete corrected Dockerfile, no explanation, no markdown fences."""

        fixed_dockerfile = self.call_llm(prompt, max_tokens=2048)

        # Strip markdown fences if present
        fixed_dockerfile = re.sub(r'^```[a-zA-Z]*\n?', '', fixed_dockerfile.strip(), flags=re.MULTILINE)
        fixed_dockerfile = re.sub(r'\n?```$', '', fixed_dockerfile.strip(), flags=re.MULTILINE)
        fixed_dockerfile = fixed_dockerfile.strip()

        if repo_path:
            dockerfile_path = Path(repo_path) / "Dockerfile"
            dockerfile_path.write_text(fixed_dockerfile)
            self.log("Fixed Dockerfile written.")

        return {"dockerfile": fixed_dockerfile}
