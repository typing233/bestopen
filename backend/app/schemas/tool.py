import uuid
from datetime import datetime
from typing import Any
from pydantic import BaseModel, HttpUrl


class ToolBase(BaseModel):
    name: str
    github_url: str
    description: str | None = None
    category: str | None = None


class ToolDetail(ToolBase):
    id: uuid.UUID
    project_type: str | None
    deploy_strategy: str | None
    required_configs: list[dict] | None
    suggested_commands: dict | None
    quickstart_md: str | None
    status: str
    failure_reason: str | None
    usage_count: int
    star_count: int | None
    built_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ToolSummary(BaseModel):
    id: uuid.UUID
    name: str
    github_url: str
    description: str | None
    category: str | None
    project_type: str | None
    deploy_strategy: str | None
    status: str
    usage_count: int
    star_count: int | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ToolListResponse(BaseModel):
    tools: list[ToolSummary]
    total: int
    page: int
    page_size: int


class BuildRequest(BaseModel):
    github_url: str
    category: str | None = None  # AI-recommended category from search


class BuildResponse(BaseModel):
    job_id: uuid.UUID
    tool_id: uuid.UUID


class BuildJobStatus(BaseModel):
    id: uuid.UUID
    tool_id: uuid.UUID
    status: str
    current_step: str | None
    retry_count: int
    error_msg: str | None
    model_config = {"from_attributes": True}


class MyBuildItem(BaseModel):
    job_id: uuid.UUID
    tool_id: uuid.UUID
    github_url: str
    tool_name: str
    job_status: str   # pending / running / success / failed
    current_step: str | None
    error_msg: str | None
    created_at: datetime
    finished_at: datetime | None
