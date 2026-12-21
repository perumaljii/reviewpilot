
import httpx

from app.services.github_app import create_github_app_jwt
from app.core.config import settings


GITHUB_API_URL: str = "https://api.github.com"


def create_installation_access_token(
    installation_id: int,
) -> str:
    app_jwt: str = create_github_app_jwt()

    url: str = (
        f"{GITHUB_API_URL}/app/installations/"
        f"{installation_id}/access_tokens"
    )

    headers: dict[str, str] = {
        "Authorization": f"Bearer {app_jwt}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    with httpx.Client(timeout=15.0) as client:
        response: httpx.Response = client.post(
            url,
            headers=headers,
        )

    response.raise_for_status()

    data: dict = response.json()
    access_token: str | None = data.get("token")

    if not access_token:
        raise ValueError(
            "GitHub did not return an installation access token"
        )

    return access_token
  
  

def get_github_installation(
    installation_id: int,
) -> dict:
    app_jwt: str = create_github_app_jwt()

    url: str = (
        f"{GITHUB_API_URL}/app/installations/{installation_id}"
    )

    headers: dict[str, str] = {
        "Authorization": f"Bearer {app_jwt}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    with httpx.Client(timeout=15.0) as client:
        response: httpx.Response = client.get(
            url,
            headers=headers,
        )

    response.raise_for_status()

    data: dict = response.json()

    if data.get("app_id") != int(settings.GITHUB_APP_ID):
        raise ValueError("Installation does not belong to this GitHub App")

    return data
