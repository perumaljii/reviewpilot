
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




def get_installation_repositories(
    installation_id: int,
) -> list[dict]:
    access_token: str = create_installation_access_token(
        installation_id
    )

    repositories: list[dict] = []
    page: int = 1

    headers: dict[str, str] = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    with httpx.Client(timeout=15.0) as client:
        while True:
            response: httpx.Response = client.get(
                f"{GITHUB_API_URL}/installation/repositories",
                headers=headers,
                params={
                    "per_page": 100,
                    "page": page,
                },
            )

            response.raise_for_status()

            data: dict = response.json()

            page_repositories: list[dict] = data.get(
                "repositories", []
            )

            repositories.extend(page_repositories)

            if len(page_repositories) < 100:
                break

            page += 1

    return repositories

