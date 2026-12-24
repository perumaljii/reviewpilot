
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    DATABASE_URL: str
    SECRET_KEY: str

    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    GITHUB_APP_ID: str
    GITHUB_APP_SLUG: str
    GITHUB_PRIVATE_KEY_PATH: Path
    GITHUB_WEBHOOK_SECRET: str
    CELERY_BROKER_URL: str

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def github_private_key_path(self) -> Path:
        if self.GITHUB_PRIVATE_KEY_PATH.is_absolute():
            return self.GITHUB_PRIVATE_KEY_PATH

        return BACKEND_DIR / self.GITHUB_PRIVATE_KEY_PATH


settings = Settings()
