import uuid
from datetime import datetime
from pydantic import BaseModel


class SessionCreate(BaseModel):
    tool_id: uuid.UUID
    # API key values — only used at docker run time, never stored
    configs: dict[str, str] = {}


class SessionStatus(BaseModel):
    id: uuid.UUID
    tool_id: uuid.UUID
    access_url: str | None
    status: str
    expires_at: datetime | None
    seconds_remaining: int | None
    renewal_count: int

    model_config = {"from_attributes": True}


class SessionCreateResponse(BaseModel):
    session_id: uuid.UUID
    access_url: str | None
    expires_at: datetime | None
