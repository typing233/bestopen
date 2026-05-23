from fastapi import APIRouter

from app.api.build import router as build_router
from app.api.tools import router as tools_router
from app.api.sessions import router as sessions_router
from app.api.auth import router as auth_router
from app.api.admin import router as admin_router
from app.api.search import router as search_router
from app.api.chat import router as chat_router

router = APIRouter()
router.include_router(auth_router, prefix="/auth", tags=["auth"])
router.include_router(admin_router, prefix="/admin", tags=["admin"])
router.include_router(search_router, prefix="/search", tags=["search"])
router.include_router(chat_router, prefix="/chat", tags=["chat"])
router.include_router(build_router, prefix="/tools", tags=["build"])
router.include_router(tools_router, prefix="/tools", tags=["tools"])
router.include_router(sessions_router, prefix="/sessions", tags=["sessions"])
