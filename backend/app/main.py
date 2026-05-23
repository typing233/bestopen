from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.database import async_engine, Base
from app.api.router import router
from app.api.proxy import router as proxy_router
from app.ws.log_stream import ws_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with async_engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
        # Safe idempotent migrations
        await conn.execute(text(
            "ALTER TABLE build_jobs ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES users(id)"
        ))
        await conn.execute(text(
            "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES users(id)"
        ))
    yield
    await async_engine.dispose()


app = FastAPI(title="OSS Experience Platform", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")
app.include_router(proxy_router, prefix="/api/session-proxy")
app.include_router(ws_router, prefix="/api")


@app.get("/api/health")
async def health():
    async with async_engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    return {"status": "ok", "db": "connected"}
