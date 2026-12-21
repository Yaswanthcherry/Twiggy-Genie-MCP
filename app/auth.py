from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Address, Cart, User, UserProfile
from app.schemas import (
    AddressCreate,
    AddressOut,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    SignupRequest,
    TokenResponse,
    UserProfileOut,
    UserProfileUpdate,
)

router = APIRouter(prefix="/api", tags=["auth"])
security = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))


def create_access_token(user_id: str, is_eval_user: bool = False) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "is_eval_user": is_eval_user,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.JWT_EXPIRE_MINUTES)).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
        )
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token",
            )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
        ) from exc

    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    return user


@router.post("/auth/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def signup(req: SignupRequest, db: Session = Depends(get_db)) -> TokenResponse:
    existing = db.execute(select(User).where(User.email == req.email)).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    user = User(
        email=req.email,
        password_hash=hash_password(req.password),
        is_eval_user=False,
    )
    db.add(user)
    db.flush()

    profile = UserProfile(
        user_id=user.id,
        city=req.city,
        diet=req.diet,
        allergens=list(req.allergens),
        default_budget=req.default_budget,
    )
    db.add(profile)
    db.add(Cart(user_id=user.id, version=1))
    db.commit()

    token = create_access_token(user.id, is_eval_user=False)
    return TokenResponse(token=token, user_id=user.id)


@router.post("/auth/login", response_model=TokenResponse)
def login(req: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    user = db.execute(select(User).where(User.email == req.email)).scalar_one_or_none()
    if user is None or not verify_password(req.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    token = create_access_token(user.id, is_eval_user=user.is_eval_user)
    return TokenResponse(token=token, user_id=user.id)


@router.post("/eval/token", response_model=EvalTokenResponse, status_code=status.HTTP_201_CREATED)
def create_eval_token(req: EvalTokenRequest, db: Session = Depends(get_db)) -> EvalTokenResponse:
    """
    Exact eval contract:
    Accepts {"diet", "allergens", "city", "budget"} -> creates fresh isolated user -> returns {"token": "..."}.
    """
    eval_uid = str(uuid.uuid4())
    user = User(
        id=eval_uid,
        email=f"eval-{eval_uid}@eval.twiggy.local",
        password_hash=hash_password(eval_uid),
        is_eval_user=True,
    )
    db.add(user)
    db.flush()

    profile = UserProfile(
        user_id=user.id,
        city=req.city,
        diet=req.diet,
        allergens=list(req.allergens or []),
        default_budget=req.budget,
    )
    db.add(profile)
    db.add(Cart(user_id=user.id, version=1))
    db.commit()

    token = create_access_token(user.id, is_eval_user=True)
    return EvalTokenResponse(token=token)


@router.get("/me/profile", response_model=UserProfileOut)
def get_my_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserProfileOut:
    profile = db.get(UserProfile, current_user.id)
    if profile is None:
        profile = UserProfile(user_id=current_user.id)
        db.add(profile)
        db.commit()
        db.refresh(profile)
    return UserProfileOut.model_validate(profile)


@router.patch("/me/profile", response_model=UserProfileOut)
def update_my_profile(
    req: UserProfileUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserProfileOut:
    profile = db.get(UserProfile, current_user.id)
    if profile is None:
        profile = UserProfile(user_id=current_user.id)
        db.add(profile)
        db.flush()

    if req.city is not None:
        profile.city = req.city
    if req.address is not None:
        profile.address = req.address
    if req.diet is not None:
        profile.diet = req.diet
    if req.allergens is not None:
        profile.allergens = list(req.allergens)
    if req.default_budget is not None:
        profile.default_budget = req.default_budget
    if req.spice_pref is not None:
        profile.spice_pref = req.spice_pref
    if req.texture_pref is not None:
        profile.texture_pref = req.texture_pref

    db.commit()
    db.refresh(profile)
    return UserProfileOut.model_validate(profile)


@router.get("/me/addresses", response_model=list[AddressOut])
def list_my_addresses(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AddressOut]:
    addresses = db.execute(
        select(Address).where(Address.user_id == current_user.id)
    ).scalars().all()
    return [AddressOut.model_validate(a) for a in addresses]


@router.post("/me/addresses", response_model=AddressOut, status_code=status.HTTP_201_CREATED)
def create_my_address(
    req: AddressCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AddressOut:
    if req.is_default:
        existing_defaults = db.execute(
            select(Address).where(Address.user_id == current_user.id, Address.is_default.is_(True))
        ).scalars().all()
        for addr in existing_defaults:
            addr.is_default = False

    address = Address(
        user_id=current_user.id,
        label=req.label,
        lat=req.lat,
        lng=req.lng,
        is_default=req.is_default,
    )
    db.add(address)
    db.commit()
    db.refresh(address)
    return AddressOut.model_validate(address)
