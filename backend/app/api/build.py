import uuid
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import get_db
from app.models import Tool, BuildJob
from app.models.user import User
from app.schemas import BuildRequest, BuildResponse, BuildJobStatus, MyBuildItem
from app.tasks.build_task import build_pipeline_task
from app.core.security import get_current_user

router = APIRouter()


@router.post("/build", response_model=BuildResponse)
async def submit_build(
    req: BuildRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Tool).where(Tool.github_url == req.github_url))
    existing = result.scalar_one_or_none()

    if existing and existing.status in ("ready", "building"):
        job_result = await db.execute(
            select(BuildJob).where(BuildJob.tool_id == existing.id).order_by(BuildJob.created_at.desc())
        )
        job = job_result.scalars().first()
        if job:
            return BuildResponse(job_id=job.id, tool_id=existing.id)

    if not existing:
        tool = Tool(
            github_url=req.github_url,
            name=req.github_url.split("/")[-1],
            status="pending",
            category=req.category,
        )
        db.add(tool)
        await db.flush()
    else:
        tool = existing
        tool.status = "pending"
        if req.category and not tool.category:
            tool.category = req.category

    job = BuildJob(tool_id=tool.id, user_id=current_user.id)
    db.add(job)
    await db.commit()
    await db.refresh(job)

    build_pipeline_task.apply_async(
        args=[str(job.id), str(tool.id), req.github_url],
        queue="build",
    )

    return BuildResponse(job_id=job.id, tool_id=tool.id)


@router.get("/my-builds", response_model=list[MyBuildItem])
async def get_my_builds(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    limit: int = Query(50, ge=1, le=200),
):
    result = await db.execute(
        select(
            BuildJob.id,
            BuildJob.tool_id,
            BuildJob.status,
            BuildJob.current_step,
            BuildJob.error_msg,
            BuildJob.created_at,
            BuildJob.finished_at,
            Tool.github_url,
            Tool.name,
        )
        .join(Tool, BuildJob.tool_id == Tool.id)
        .where(BuildJob.user_id == current_user.id)
        .order_by(BuildJob.created_at.desc())
        .limit(limit)
    )
    return [
        MyBuildItem(
            job_id=row.id,
            tool_id=row.tool_id,
            github_url=row.github_url,
            tool_name=row.name,
            job_status=row.status,
            current_step=row.current_step,
            error_msg=row.error_msg,
            created_at=row.created_at,
            finished_at=row.finished_at,
        )
        for row in result
    ]


@router.get("/build/{job_id}", response_model=BuildJobStatus)
async def get_build_status(job_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(BuildJob).where(BuildJob.id == job_id))
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Build job not found")
    return job
