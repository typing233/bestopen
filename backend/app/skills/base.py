import json
import logging
from datetime import datetime

import openai
import redis

from app.config import settings

logger = logging.getLogger(__name__)


class BaseSkill:
    def __init__(self, job_id: str):
        self.job_id = job_id
        self._redis = redis.from_url(settings.REDIS_URL, decode_responses=True)
        self._llm = openai.OpenAI(
            base_url=settings.LLM_OPENAI_API_BASE,
            api_key=settings.LLM_API_KEY,
        )

    def log(self, message: str, level: str = "info") -> None:
        payload = json.dumps({
            "type": "log",
            "level": level,
            "message": message,
            "ts": datetime.utcnow().isoformat(),
        })
        try:
            self._redis.publish(f"build:{self.job_id}:logs", payload)
        except Exception:
            pass
        logger.info("[skill:%s] %s", self.job_id[:8], message)

    def publish_step(self, step: str) -> None:
        payload = json.dumps({
            "type": "step",
            "step": step,
            "ts": datetime.utcnow().isoformat(),
        })
        try:
            self._redis.publish(f"build:{self.job_id}:logs", payload)
        except Exception:
            pass

    def call_llm(
        self,
        prompt: str,
        system: str | None = None,
        max_tokens: int = 4096,
    ) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        response = self._llm.chat.completions.create(
            model=settings.LLM_MODEL,
            messages=messages,
            max_tokens=max_tokens,
        )
        content = response.choices[0].message.content
        if not content:
            raise RuntimeError("Empty response from LLM")
        return content

    def close(self) -> None:
        try:
            self._redis.close()
        except Exception:
            pass
