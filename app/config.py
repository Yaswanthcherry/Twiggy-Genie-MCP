from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    DATABASE_URL: str = "sqlite:///./twiggy.db"
    JWT_SECRET_KEY: str = "twiggy-dev-secret-change-in-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 60 * 24

    # Comma-separated production origins (e.g. https://twiggy-genie.vercel.app)
    ALLOWED_ORIGINS: str = ""

    # Background order-status simulator settings (18s default so cancel_order can be tested live)
    ENABLE_ORDER_SIMULATOR: bool = True
    ORDER_SIM_INTERVAL_SECONDS: float = Field(
        default=18.0,
        validation_alias=AliasChoices("ORDER_SIM_INTERVAL_SECONDS", "ORDER_STATUS_INTERVAL_SECONDS"),
    )

    # Dataset path
    DATASET_DIR: str = "data/twiggy_genie_v1"

    # MCP & LLM settings for Phase 3 Genie agent
    MCP_SERVER_URL: str = "http://127.0.0.1:8000/mcp/"
    LLM_PROVIDER: str = "gemini"  # gemini | deterministic
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-2.5-flash"
    MAX_TOOL_ITERATIONS: int = 6
    GROQ_API_KEY: str | None = None
    OPENAI_API_KEY: str | None = None

    def is_gemini_enabled(self) -> bool:
        key = (self.GEMINI_API_KEY or "").strip()
        return (
            self.LLM_PROVIDER.strip().lower() == "gemini"
            and bool(key)
            and key != "PASTE_YOUR_GEMINI_API_KEY_HERE"
        )

    def cors_origins(self) -> list[str]:
        origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
        if self.ALLOWED_ORIGINS:
            for item in self.ALLOWED_ORIGINS.split(","):
                cleaned = item.strip().rstrip("/")
                if cleaned and cleaned not in origins:
                    origins.append(cleaned)
        return origins


settings = Settings()
