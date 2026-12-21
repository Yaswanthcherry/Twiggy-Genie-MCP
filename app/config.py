from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    DATABASE_URL: str = "sqlite:///./twiggy.db"
    JWT_SECRET_KEY: str = "twiggy-dev-secret-change-in-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 60 * 24

    # Background order-status simulator settings
    ENABLE_ORDER_SIMULATOR: bool = True
    ORDER_STATUS_INTERVAL_SECONDS: float = 5.0

    # Dataset path
    DATASET_DIR: str = "data/twiggy_genie_v1"

    # MCP & LLM settings for Phase 3 Genie agent
    MCP_SERVER_URL: str = "http://127.0.0.1:8000/mcp/"
    LLM_PROVIDER: str = "gemini"  # gemini | deterministic
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GROQ_API_KEY: str | None = None
    OPENAI_API_KEY: str | None = None

    def is_gemini_enabled(self) -> bool:
        key = (self.GEMINI_API_KEY or "").strip()
        return (
            self.LLM_PROVIDER.strip().lower() == "gemini"
            and bool(key)
            and key != "PASTE_YOUR_GEMINI_API_KEY_HERE"
        )


settings = Settings()
