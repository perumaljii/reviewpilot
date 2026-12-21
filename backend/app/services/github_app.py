
from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import settings


def create_github_app_jwt() -> str:
    private_key: str = settings.github_private_key_path.read_text(
        encoding="utf-8"
    )

    now: datetime = datetime.now(timezone.utc)

    payload: dict[str, str | int] = {
        "iat": int((now - timedelta(seconds=60)).timestamp()),
        "exp": int((now + timedelta(minutes=9)).timestamp()),
        "iss": settings.GITHUB_APP_ID,
    }

    token: str = jwt.encode(
        payload,
        private_key,
        algorithm="RS256",
    )

    return token
