import secrets
import uuid
import httpx
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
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
    state: str = Query(...),
    db: Session = Depends(get_db),
) -> dict[str, str]:

    # 1. Validate the setup action
    if setup_action not in {"install", "update"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid GitHub setup action",
        )

    # 2. Find and lock the state record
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

    # 3. Check state expiry
    now: datetime = datetime.now(timezone.utc)

    if installation_state.expires_at <= now:
        db.delete(installation_state)
        db.commit()

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="GitHub installation state has expired",
        )

    user_id: uuid.UUID = installation_state.user_id

    # 4. Verify installation with GitHub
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

    # 5. Get GitHub account details
    account: dict = installation_data.get("account") or {}
    account_login: str | None = account.get("login")
    account_type: str | None = account.get("type")

    if not account_login or not account_type:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="GitHub returned incomplete installation details",
        )

    # 6. Check whether installation already exists
    existing_installation: GitHubInstallation | None = db.scalar(
        select(GitHubInstallation).where(
            GitHubInstallation.installation_id == installation_id
        )
    )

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

    # 7. Consume the state after successful processing
    db.delete(installation_state)
    db.commit()

    return {
        "message": "GitHub installation connected successfully",
        "account": account_login,
        "setup_action": setup_action,
    }