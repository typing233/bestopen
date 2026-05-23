import uuid
from datetime import datetime
from sqlalchemy import String, Integer, Boolean, DateTime, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID, JSONB

from app.database import Base


class Tool(Base):
    __tablename__ = "tools"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    github_url: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    image_name: Mapped[str | None] = mapped_column(String(200))
    image_tag: Mapped[str | None] = mapped_column(String(100))
    project_type: Mapped[str | None] = mapped_column(String(50))
    deploy_strategy: Mapped[str | None] = mapped_column(String(50))
    required_configs: Mapped[dict | None] = mapped_column(JSONB)
    needs_samples: Mapped[bool] = mapped_column(Boolean, default=False)  # deprecated, kept for DB compat
    suggested_commands: Mapped[dict | None] = mapped_column(JSONB)
    quickstart_md: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(100))
    # status: pending / building / ready / failed / unsupported
    status: Mapped[str] = mapped_column(String(50), default="pending")
    failure_reason: Mapped[str | None] = mapped_column(Text)
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    star_count: Mapped[int | None] = mapped_column(Integer)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)
    built_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
