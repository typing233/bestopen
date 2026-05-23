import uuid
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.database import get_db
from app.models import Tool
from app.schemas import ToolDetail, ToolListResponse, ToolSummary

router = APIRouter()


@router.get("", response_model=ToolListResponse)
async def list_tools(
    category: str | None = None,
    status: str = "ready",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    q = select(Tool)
    if status:
        q = q.where(Tool.status == status)
    if category:
        q = q.where(Tool.category == category)

    total_result = await db.execute(select(func.count()).select_from(q.subquery()))
    total = total_result.scalar_one()

    q = q.order_by(Tool.usage_count.desc()).offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(q)
    tools = result.scalars().all()

    return ToolListResponse(
        tools=[ToolSummary.model_validate(t) for t in tools],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{tool_id}", response_model=ToolDetail)
async def get_tool(tool_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Tool).where(Tool.id == tool_id))
    tool = result.scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    return tool
