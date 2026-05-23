from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import get_db
from app.models.user import User, InviteCode
from app.schemas.auth import RegisterRequest, LoginRequest, TokenResponse, UserInfo
from app.core.security import hash_password, verify_password, create_access_token, get_current_user

router = APIRouter()


@router.post("/register", response_model=UserInfo, status_code=201)
async def register(req: RegisterRequest, db: AsyncSession = Depends(get_db)):
    # Validate invite code (must exist and be unused)
    code_result = await db.execute(
        select(InviteCode).where(
            InviteCode.code == req.invite_code.upper(),
            InviteCode.used_by_id == None,  # noqa: E711
        )
    )
    invite = code_result.scalar_one_or_none()
    if not invite:
        raise HTTPException(status_code=400, detail="Invalid or already used invite code")

    # Check uniqueness
    dup = await db.execute(
        select(User).where((User.email == req.email) | (User.username == req.username))
    )
    if dup.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Username or email already registered")

    user = User(
        username=req.username,
        email=req.email,
        password_hash=hash_password(req.password),
    )
    db.add(user)
    await db.flush()

    invite.used_by_id = user.id
    invite.used_at = datetime.utcnow()

    await db.commit()
    return UserInfo(id=str(user.id), username=user.username, email=user.email, is_admin=user.is_admin)


@router.post("/login", response_model=TokenResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == req.email))
    user = result.scalar_one_or_none()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")

    return TokenResponse(access_token=create_access_token(str(user.id)))


@router.get("/me", response_model=UserInfo)
async def me(current_user: User = Depends(get_current_user)):
    return UserInfo(
        id=str(current_user.id),
        username=current_user.username,
        email=current_user.email,
        is_admin=current_user.is_admin,
    )
