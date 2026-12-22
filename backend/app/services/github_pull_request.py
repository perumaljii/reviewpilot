
import httpx

from app.services.github_installation import (
    create_installation_access_token,
)

GITHUB_API_URL: str = "https://api.github.com"


def get_repository_pull_requests(
    installation_id: int,
    owner_login: str,
    repository_name: str,
) -> list[dict]:

    # Generate a GitHub installation access token
    access_token: str = create_installation_access_token(
        installation_id
    )

    pull_requests: list[dict] = []
    page: int = 1

    headers: dict[str, str] = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    with httpx.Client(timeout=15.0) as client:
        while True:
            response: httpx.Response = client.get(
                (
                    f"{GITHUB_API_URL}/repos/"
                    f"{owner_login}/{repository_name}/pulls"
                ),
                headers=headers,
                params={
                    "state": "all",
                    "per_page": 100,
                    "page": page,
                },
            )

            response.raise_for_status()

            page_pull_requests: list[dict] = response.json()

            pull_requests.extend(page_pull_requests)

            if len(page_pull_requests) < 100:
                break

            page += 1

    return pull_requests
