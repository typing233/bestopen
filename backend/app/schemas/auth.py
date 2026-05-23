from datetime import datetime
from pydantic import BaseModel, EmailStr


class RegisterRequest(BaseModel):
    username: str
    email: EmailStr
    password: str
    invite_code: str


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserInfo(BaseModel):
    id: str
    username: str
    email: str
    is_admin: bool

    class Config:
        from_attributes = True


class InviteCodeInfo(BaseModel):
    id: str
    code: str
    note: str | None
    used_by_id: str | None
    used_at: datetime | None
    created_at: datetime

    class Config:
        from_attributes = True


class AdminSetupRequest(BaseModel):
    email: EmailStr
    password: str
    username: str = "admin"


class InviteCodeCreate(BaseModel):
    note: str | None = None
