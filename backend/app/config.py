from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str
    SYNC_DATABASE_URL: str
    REDIS_URL: str = "redis://redis:6379/0"
    CELERY_BROKER_URL: str = "redis://redis:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://redis:6379/2"
    REGISTRY_URL: str = "localhost:5000"
    # OpenAI-compatible endpoint for Hermes agent and skill LLM calls.
    # Use the /v1 path so Hermes routes through the OpenAI adapter (not the
    # Anthropic adapter). The Anthropic adapter on DeepSeek's /anthropic endpoint
    # does not correctly preserve thinking blocks in message history (Hermes
    # bug #16748), causing HTTP 400 on every multi-turn conversation.
    LLM_API_BASE: str = "https://api.deepseek.com/v1"
    # OpenAI-compatible endpoint used by github_search and skill LLM calls
    LLM_OPENAI_API_BASE: str = "https://api.deepseek.com"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "deepseek-v4-flash"
    DOMAIN: str = "localhost"
    SECRET_KEY: str
    GITHUB_TOKEN: str = ""
    TAVILY_API_KEY: str = ""  # set to enable Tavily web search (tavily.com free tier)
    GOOGLE_API_KEY: str = ""  # Google Custom Search JSON API key
    GOOGLE_CSE_ID: str = ""   # Google Custom Search Engine ID (cx)
    BING_API_KEY: str = ""    # Bing Web Search API key (Azure Cognitive Services)

    model_config = {"env_file": ".env"}


settings = Settings()
