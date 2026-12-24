import secrets
import uuid
import httpx
import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import settings
from app.database.session import get_db
from app.models.github_installation_state import GitHubInstallationState
from app.models.user import User
from app.services.github_installation import get_github_installation
from app.models.github_installation import GitHubInstallation
from sqlalchemy import select
from uuid import UUID
from app.models.repository import Repository
from app.services.github_installation import get_installation_repositories
from app.services.github_pull_request import get_repository_pull_requests
from app.models.pull_request import PullRequest
from app.services.github_webhook import verify_webhook_signature
from app.models.webhook_event import WebhookEvent
from sqlalchemy.exc import IntegrityError
from app.workers.tasks.webhook_tasks import process_webhook



router = APIRouter()


@router.get("/install")
def install_github_app(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RedirectResponse:

    state: str = secrets.token_urlsafe(32)

    expires_at: datetime = datetime.now(timezone.utc) + timedelta(
        minutes=10
    )

    installation_state = GitHubInstallationState(
        user_id=current_user.id,
        state=state,
        expires_at=expires_at,
    )

    db.add(installation_state)
    db.commit()

    installation_url: str = (
        f"https://github.com/apps/{settings.GITHUB_APP_SLUG}"
        f"/installations/new?state={state}"
    )

    return RedirectResponse(
        url=installation_url,
        status_code=302,
    )
    
    
    

@router.get("/callback")
def github_callback(
    installation_id: int = Query(...),
    setup_action: str = Query(...),
    state: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, str]:

    # 1. Validate the setup action
    if setup_action not in {"install", "update"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid GitHub setup action",
        )

    # 2. Verify the installation with GitHub
    try:
        installation_data: dict = get_github_installation(
            installation_id
        )
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="GitHub could not verify the installation",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to connect to GitHub",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    # 3. Get GitHub account details
    account: dict = installation_data.get("account") or {}
    account_login: str | None = account.get("login")
    account_type: str | None = account.get("type")

    if not account_login or not account_type:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="GitHub returned incomplete installation details",
        )

    # 4. Find the existing installation record
    existing_installation: GitHubInstallation | None = db.scalar(
        select(GitHubInstallation).where(
            GitHubInstallation.installation_id == installation_id
        )
    )

    # 5. Identify the ReviewPilot user
    user_id: uuid.UUID

    if state is not None:
        # Initial installation or update with state
        installation_state: GitHubInstallationState | None = db.scalar(
            select(GitHubInstallationState)
            .where(GitHubInstallationState.state == state)
            .with_for_update()
        )

        if installation_state is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or already-used state",
            )

        now: datetime = datetime.now(timezone.utc)

        if installation_state.expires_at <= now:
            db.delete(installation_state)
            db.commit()

            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="GitHub installation state has expired",
            )

        user_id = installation_state.user_id

    else:
        # Direct update from GitHub settings
        if setup_action != "update":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="State is required for a new installation",
            )

        if existing_installation is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Existing GitHub installation not found",
            )

        # Identify the user from the existing installation
        user_id = existing_installation.user_id

    # 6. Create or update the installation record
    if existing_installation is not None:
        if existing_installation.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This GitHub installation belongs to another user",
            )

        existing_installation.account_login = account_login
        existing_installation.account_type = account_type
        existing_installation.is_active = True

    else:
        new_installation = GitHubInstallation(
            user_id=user_id,
            installation_id=installation_id,
            account_login=account_login,
            account_type=account_type,
            is_active=True,
        )
        db.add(new_installation)

    # 7. Consume state only when one was supplied
    if state is not None:
        db.delete(installation_state)

    db.commit()

    return {
        "message": "GitHub installation connected successfully",
        "account": account_login,
        "setup_action": setup_action,
    }



@router.post("/installations/{installation_record_id}/repositories/sync")
def sync_repositories(
    installation_record_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int | str]:

    # 1. Find the installation belonging to the logged-in user
    installation: GitHubInstallation | None = db.scalar(
        select(GitHubInstallation).where(
            GitHubInstallation.id == installation_record_id,
            GitHubInstallation.user_id == current_user.id,
            GitHubInstallation.is_active.is_(True),
        )
    )

    if installation is None:
        raise HTTPException(
            status_code=404,
            detail="GitHub installation not found",
        )

    # 2. Fetch repositories from GitHub
    try:
        github_repositories: list[dict] = (
            get_installation_repositories(
                installation.installation_id
            )
        )
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail="GitHub API returned an error",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail="Unable to connect to GitHub",
        ) from exc

    # 3. Get existing repositories for this installation
    existing_repositories: list[Repository] = list(
        db.scalars(
            select(Repository).where(
                Repository.installation_id == installation.id
            )
        ).all()
    )

    existing_by_github_id: dict[int, Repository] = {
        repository.github_repo_id: repository
        for repository in existing_repositories
    }

    fetched_ids: set[int] = set()
    created_count: int = 0
    updated_count: int = 0

    # 4. Insert new repositories or update existing ones
    for github_repo in github_repositories:
        github_repo_id: int = github_repo["id"]
        owner: dict = github_repo["owner"]

        fetched_ids.add(github_repo_id)

        repository: Repository | None = (
            existing_by_github_id.get(github_repo_id)
        )

        if repository is None:
            repository = Repository(
                installation_id=installation.id,
                github_repo_id=github_repo_id,
                name=github_repo["name"],
                full_name=github_repo["full_name"],
                owner_login=owner["login"],
                is_private=github_repo["private"],
                default_branch=github_repo.get("default_branch"),
                html_url=github_repo["html_url"],
                is_active=True,
            )
            db.add(repository)
            created_count += 1

        else:
            repository.name = github_repo["name"]
            repository.full_name = github_repo["full_name"]
            repository.owner_login = owner["login"]
            repository.is_private = github_repo["private"]
            repository.default_branch = github_repo.get(
                "default_branch"
            )
            repository.html_url = github_repo["html_url"]
            repository.is_active = True

            updated_count += 1

    # 5. Mark repositories no longer accessible as inactive
    inactive_count: int = 0

    for repository in existing_repositories:
        if repository.github_repo_id not in fetched_ids:
            if repository.is_active:
                repository.is_active = False
                inactive_count += 1

    # 6. Save changes
    db.commit()

    return {
        "message": "Repositories synchronized successfully",
        "total_repositories": len(github_repositories),
        "created": created_count,
        "updated": updated_count,
        "deactivated": inactive_count,
    }
    
    


# Helper function
def parse_github_datetime(value: str) -> datetime:
    return datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )
    

@router.post("/repositories/{repository_id}/pull-requests/sync")
def sync_pull_requests(
    repository_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int | str]:

    # 1. Find the repository and verify ownership
    repository: Repository | None = db.scalar(
        select(Repository)
        .join(
            GitHubInstallation,
            Repository.installation_id == GitHubInstallation.id,
        )
        .where(
            Repository.id == repository_id,
            Repository.is_active.is_(True),
            GitHubInstallation.user_id == current_user.id,
            GitHubInstallation.is_active.is_(True),
        )
    )

    if repository is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repository not found",
        )

    # 2. Get the GitHub installation
    installation: GitHubInstallation | None = db.get(
        GitHubInstallation,
        repository.installation_id,
    )

    if installation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="GitHub installation not found",
        )

    # 3. Fetch pull requests from GitHub
    try:
        github_pull_requests: list[dict] = (
            get_repository_pull_requests(
                installation_id=installation.installation_id,
                owner_login=repository.owner_login,
                repository_name=repository.name,
            )
        )

    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="GitHub API returned an error",
        ) from exc

    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to connect to GitHub",
        ) from exc

    # 4. Get existing pull requests from our database
    existing_pull_requests: list[PullRequest] = list(
        db.scalars(
            select(PullRequest).where(
                PullRequest.repository_id == repository.id
            )
        ).all()
    )

    existing_by_github_id: dict[int, PullRequest] = {
        pull_request.github_pr_id: pull_request
        for pull_request in existing_pull_requests
    }

    # 5. Insert new PRs or update existing PRs
    created_count: int = 0
    updated_count: int = 0

    for github_pr in github_pull_requests:

        github_pr_id: int = github_pr["id"]

        author: dict = github_pr["user"]
        head: dict = github_pr["head"]
        base: dict = github_pr["base"]

        pr_data: dict = {
            "pr_number": github_pr["number"],
            "title": github_pr["title"],
            "body": github_pr.get("body"),
            "state": github_pr["state"],
            "is_draft": github_pr["draft"],
            "author_login": author["login"],
            "head_branch": head["ref"],
            "base_branch": base["ref"],
            "head_sha": head["sha"],
            "base_sha": base["sha"],
            "html_url": github_pr["html_url"],
            "github_created_at": parse_github_datetime(
                github_pr["created_at"]
            ),
            "github_updated_at": parse_github_datetime(
                github_pr["updated_at"]
            ),
            "closed_at": (
                parse_github_datetime(github_pr["closed_at"])
                if github_pr.get("closed_at")
                else None
            ),
            "merged_at": (
                parse_github_datetime(github_pr["merged_at"])
                if github_pr.get("merged_at")
                else None
            ),
        }

        existing_pr: PullRequest | None = (
            existing_by_github_id.get(github_pr_id)
        )

        if existing_pr is None:
            new_pr = PullRequest(
                repository_id=repository.id,
                github_pr_id=github_pr_id,
                **pr_data,
            )

            db.add(new_pr)
            created_count += 1

        else:
            for field, value in pr_data.items():
                setattr(existing_pr, field, value)

            updated_count += 1

    # 6. Save changes
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "message": "Pull requests synchronized successfully",
        "total_pull_requests": len(github_pull_requests),
        "created": created_count,
        "updated": updated_count,
    }
    
    
    


@router.post("/webhook")
async def github_webhook(
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    payload: bytes = await request.body()

    signature: str | None = request.headers.get("X-Hub-Signature-256")

    if not verify_webhook_signature(payload, signature):
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature",
        )

    delivery_id: str | None = request.headers.get("X-GitHub-Delivery")
    event_name: str | None = request.headers.get("X-GitHub-Event")

    if not delivery_id or not event_name:
        raise HTTPException(
            status_code=400,
            detail="Missing GitHub webhook headers",
        )

    try:
        webhook_payload: dict = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(
            status_code=400,
            detail="Invalid webhook payload",
        )

    action: str | None = webhook_payload.get("action")

    webhook_event = WebhookEvent(
        delivery_id=delivery_id,
        event_name=event_name,
        action=action,
        payload=webhook_payload,
        status="pending",
    )

    db.add(webhook_event)

    try:
        db.commit()
        db.refresh(webhook_event)

    except IntegrityError:
        db.rollback()
        return {"message": "Webhook delivery already received"}

    # Enqueue the background task after database commit
    process_webhook.delay(str(webhook_event.id))

    return {"message": "Webhook received successfully"}
