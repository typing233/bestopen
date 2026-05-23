from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_

from app.database import get_db
from app.models import Tool
from app.core.github_search import build_strategy, search_github_repos

router = APIRouter()


class SearchRequest(BaseModel):
    query: str


@router.post("")
async def search_tools(req: SearchRequest, db: AsyncSession = Depends(get_db)):
    """
    Natural language tool search.

    1. Extract keywords from the user's query via LLM (single call).
    2. Search existing ready tools in the database (shared across all users).
    3. Search GitHub for matching repositories (reuses same LLM strategy).
    4. Return both sets so the frontend can show "ready to use" vs "build this".
    """
    strategy = await build_strategy(req.query)
    keywords = strategy.get("keywords", [req.query])

    # --- Search existing ready tools ---
    if keywords:
        conditions = [
            or_(
                Tool.name.ilike(f"%{kw}%"),
                Tool.description.ilike(f"%{kw}%"),
                Tool.category.ilike(f"%{kw}%"),
            )
            for kw in keywords
        ]
        db_result = await db.execute(
            select(Tool)
            .where(Tool.status == "ready", or_(*conditions))
            .order_by(Tool.usage_count.desc())
            .limit(5)
        )
        existing_tools = db_result.scalars().all()
    else:
        existing_tools = []

    # --- Search GitHub (reuse the same strategy — no second LLM call) ---
    github_results = await search_github_repos(keywords, query=req.query, _strategy=strategy)

    # Remove GitHub results that are already deployed in our platform
    deployed_urls = {t.github_url for t in existing_tools}
    github_results = [r for r in github_results if r["url"] not in deployed_urls]

    return {
        "query": req.query,
        "keywords": keywords,
        "existing_tools": [
            {
                "id": str(t.id),
                "name": t.name,
                "description": t.description,
                "category": t.category,
                "usage_count": t.usage_count,
                "deploy_strategy": t.deploy_strategy,
                "github_url": t.github_url,
            }
            for t in existing_tools
        ],
        "github_results": github_results,
    }
