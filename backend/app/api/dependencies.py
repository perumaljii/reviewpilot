
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.session import get_db
from app.models.revoked_token import RevokedToken
from app.models.user import User

oauth2_scheme = HTTPBearer()


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    token = credentials.credentials

    try:
        payload: dict = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )

        user_id: str | None = payload.get("sub")
        token_id: str | None = payload.get("jti")

        if user_id is None or token_id is None:
            raise credentials_exception

        parsed_user_id: UUID = UUID(user_id)

    except (jwt.InvalidTokenError, ValueError):
        raise credentials_exception

    revoked_token: RevokedToken | None = db.scalar(
        select(RevokedToken).where(
            RevokedToken.jti == token_id
        )
    )

    if revoked_token is not None:
        raise credentials_exception

    user: User | None = db.get(User, parsed_user_id)

    if user is None or not user.is_active:
        raise credentials_exception

    return user
