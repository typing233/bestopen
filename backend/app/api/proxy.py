import asyncio
import uuid

import httpx
import websockets
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Session

router = APIRouter()

_STARTING_HTML = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="3">
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{background:#0f172a;color:#94a3b8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;flex-direction:column;gap:16px}
.spinner{width:36px;height:36px;border:3px solid #1e293b;border-top-color:#3b82f6;border-radius:50%;animation:spin 0.8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
p{font-size:14px;color:#64748b}
</style>
</head>
<body>
<div class="spinner"></div>
<p>服务启动中，请稍候...</p>
</body>
</html>""".encode("utf-8")

_SKIP_REQ_HEADERS = frozenset({
    "host", "connection", "keep-alive", "proxy-authenticate",
    "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade",
})

_SKIP_RESP_HEADERS = frozenset({
    "content-encoding", "content-length", "transfer-encoding", "connection",
    "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
})


async def _session_port(session_id: str, db: AsyncSession) -> int:
    try:
        sid = uuid.UUID(session_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Session not found")
    result = await db.execute(select(Session).where(Session.id == sid))
    session = result.scalar_one_or_none()
    if not session or session.status != "running":
        raise HTTPException(status_code=404, detail="Session not found or not running")
    return int(session.subdomain)


def _container_upstream(session_id: str, port: int) -> str:
    """Return the upstream base URL for a session container.

    New sessions: containers are on the 'proxy' Docker network, reachable by name.
    Legacy sessions (subdomain >= 40000): containers used host-port mapping.
    """
    if port >= 40000:
        return f"http://host.docker.internal:{port}"
    container_name = f"session-{session_id.replace('-', '')}"
    return f"http://{container_name}:{port}"

def _rewrite_location(location: str, upstream_base: str, session_id: str) -> str | None:
    """Rewrite a redirect Location that points at the container's internal base URL
    back through the proxy, so the browser never tries to resolve the container hostname.

    upstream_base looks like: http://session-{hex}:{port}
    Returns the rewritten proxy-relative URL, or None if no rewrite needed.
    """
    base = upstream_base.rstrip("/")
    if not location.startswith(base):
        return None
    path = location[len(base):]  # e.g. /file=output.pdf
    proxy_prefix = f"/api/session-proxy/{session_id}"
    # Avoid doubling the prefix if the container echoed it back
    if path.startswith(proxy_prefix):
        path = path[len(proxy_prefix):]
    return proxy_prefix + (path or "/")



@router.api_route(
    "/{session_id}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
    include_in_schema=False,
)
async def proxy_root_redirect(session_id: str, request: Request):
    qs = request.url.query
    target = f"/api/session-proxy/{session_id}/" + (f"?{qs}" if qs else "")
    return RedirectResponse(url=target, status_code=307)


@router.api_route(
    "/{session_id}/{path:path}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
    include_in_schema=False,
)
async def proxy_http(
    session_id: str,
    path: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    port = await _session_port(session_id, db)
    qs = str(request.url.query)
    base = f"/api/session-proxy/{session_id}"
    upstream_path = f"{base}/{path}" if path else f"{base}/"
    upstream_base = _container_upstream(session_id, port)
    target = f"{upstream_base}{upstream_path}" + (f"?{qs}" if qs else "")

    req_headers = {k: v for k, v in request.headers.items() if k.lower() not in _SKIP_REQ_HEADERS}
    body = await request.body()

    _timeout = httpx.Timeout(connect=5.0, read=120.0, write=120.0, pool=5.0)

    # Special case: Streamlit host-config needs JSON patching (small response, non-streaming)
    if path.endswith("_stcore/host-config"):
        async with httpx.AsyncClient(timeout=_timeout, follow_redirects=False) as client:
            try:
                upstream = await client.request(request.method, target, headers=req_headers, content=body)
            except httpx.ConnectError:
                return Response(
                    content=_STARTING_HTML,
                    status_code=503,
                    headers={"Content-Type": "text/html; charset=utf-8"},
                )
        resp_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in _SKIP_RESP_HEADERS}
        try:
            data = upstream.json()
            host = request.headers.get("host", "").split(":")[0]
            for scheme in ("http", "https"):
                origin = f"{scheme}://{host}"
                if origin not in data.get("allowedOrigins", []):
                    data.setdefault("allowedOrigins", []).append(origin)
            return JSONResponse(content=data, status_code=upstream.status_code)
        except Exception:
            return Response(content=upstream.content, status_code=upstream.status_code, headers=resp_headers)

    # All other requests — use streaming so large file downloads (e.g. translated PDFs)
    # are piped directly to the browser without buffering the entire body in memory.
    client = httpx.AsyncClient(timeout=_timeout, follow_redirects=False)
    try:
        req = client.build_request(request.method, target, headers=req_headers, content=body)
        upstream = await client.send(req, stream=True)
    except httpx.ConnectError:
        await client.aclose()
        return Response(
            content=_STARTING_HTML,
            status_code=503,
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    resp_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in _SKIP_RESP_HEADERS}

    # Rewrite redirect Location headers that point at the container's internal hostname.
    # Without this, the browser gets e.g. Location: http://session-xxx:7860/file=out.pdf
    # and fails with "server IP address could not be found".
    if upstream.status_code in (301, 302, 303, 307, 308):
        location = resp_headers.get("location", "")
        if location:
            rewritten = _rewrite_location(location, upstream_base, session_id)
            if rewritten:
                resp_headers["location"] = rewritten

    async def _iter_body():
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(_iter_body(), status_code=upstream.status_code, headers=resp_headers)


@router.websocket("/{session_id}/{path:path}")
async def proxy_websocket(
    session_id: str,
    path: str,
    client_ws: WebSocket,
    db: AsyncSession = Depends(get_db),
):
    port = await _session_port(session_id, db)
    qs = str(client_ws.query_params)
    base = f"/api/session-proxy/{session_id}"
    upstream_path = f"{base}/{path}" if path else f"{base}/"
    upstream_base = _container_upstream(session_id, port).replace("http://", "ws://")
    upstream_url = f"{upstream_base}{upstream_path}" + (f"?{qs}" if qs else "")

    # Forward the browser's requested subprotocol (e.g. Streamlit sends its own).
    # Without echoing it back in accept(), the browser rejects the handshake.
    sp_header = client_ws.headers.get("sec-websocket-protocol", "")
    subprotocols = [s.strip() for s in sp_header.split(",") if s.strip()]
    await client_ws.accept(subprotocol=subprotocols[0] if subprotocols else None)

    try:
        async with websockets.connect(
            upstream_url,
            subprotocols=subprotocols if subprotocols else None,
        ) as upstream_ws:

            async def to_upstream():
                try:
                    while True:
                        msg = await client_ws.receive()
                        if msg["type"] == "websocket.disconnect":
                            break
                        if "bytes" in msg and msg["bytes"] is not None:
                            await upstream_ws.send(msg["bytes"])
                        elif "text" in msg and msg["text"] is not None:
                            await upstream_ws.send(msg["text"])
                except Exception:
                    pass

            async def to_client():
                try:
                    async for msg in upstream_ws:
                        if isinstance(msg, bytes):
                            await client_ws.send_bytes(msg)
                        else:
                            await client_ws.send_text(msg)
                except Exception:
                    pass

            tasks = [asyncio.create_task(to_upstream()), asyncio.create_task(to_client())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    except Exception:
        pass
    finally:
        try:
            await client_ws.close()
        except Exception:
            pass
