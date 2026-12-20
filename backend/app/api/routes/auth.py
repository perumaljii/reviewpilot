from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from fastapi.security import HTTPAuthorizationCredentials

from app.core.security import create_access_token, hash_password, verify_password
from app.database.session import get_db
from app.models.user import User
from app.schemas.auth import SignupRequest, SignupResponse, LoginRequest
from app.api.dependencies import get_current_user, oauth2_scheme
from app.models.revoked_token import RevokedToken
from app.core.config import settings
from datetime import datetime, timezone
import jwt

router = APIRouter()


@router.post(
    "/signup",
    response_model=SignupResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(
    payload: SignupRequest,
    db: Session = Depends(get_db),
) -> SignupResponse:

    email: str = str(payload.email).lower()

    # Check whether the email is already registered
    existing_user: User | None = db.scalar(
        select(User).where(User.email == email)
    )

    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        )

    # Hash the password
    hashed_password: str = hash_password(payload.password)

    # Create user
    user: User = User(
        first_name=payload.first_name,
        last_name=payload.last_name,
        email=email,
        password_hash=hashed_password,
    )

    db.add(user)

    try:
        db.commit()
        db.refresh(user)

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        )

    # Generate JWT access token
    access_token: str = create_access_token(str(user.id))

    return SignupResponse(
        access_token=access_token,
        token_type="bearer",
        user=user,
    )
    
    
    
@router.post(
    "/login",
    response_model=SignupResponse,
    status_code=status.HTTP_200_OK,
)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> SignupResponse:
    email: str = str(payload.email).lower()

    user: User | None = db.scalar(
        select(User).where(User.email == email)
    )

    if user is None or not verify_password(
        payload.password,
        user.password_hash,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive",
        )

    access_token: str = create_access_token(str(user.id))

    return SignupResponse(
        access_token=access_token,
        token_type="bearer",
        user=user,
    )
    
    
    
@router.post(
    "/logout",
    status_code=status.HTTP_200_OK,
)
def logout(
    current_user: User = Depends(get_current_user),
    credentials: HTTPAuthorizationCredentials = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    
    token: str = credentials.credentials
    payload: dict = jwt.decode(
        token,
        settings.SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
    )

    token_id: str = payload["jti"]
    expires_at: datetime = datetime.fromtimestamp(
        payload["exp"],
        tz=timezone.utc,
    )

    revoked_token: RevokedToken = RevokedToken(
        jti=token_id,
        user_id=current_user.id,
        expires_at=expires_at,
    )

    db.add(revoked_token)
    db.commit()

    return {"message": "Successfully logged out"}