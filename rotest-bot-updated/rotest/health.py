"""Tiny HTTP health endpoint so a Render web service can stay bound to $PORT."""

from __future__ import annotations

import asyncio
import logging
import os

log = logging.getLogger(__name__)

OK = b"ok"
NOT_FOUND = b"not found"


def resolve_port(configured: int = 8080) -> int:
    raw = os.environ.get("PORT") or os.environ.get("HEALTH_PORT")
    if raw:
        try:
            return int(raw)
        except ValueError:
            log.warning("Invalid PORT/HEALTH_PORT %r; falling back to %s", raw, configured)
    return int(configured or 8080)


async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        data = await asyncio.wait_for(reader.read(4096), timeout=5)
        first = data.decode("latin-1", errors="ignore").split("\n", 1)[0]
        parts = first.split()
        path = parts[1].split("?")[0] if len(parts) >= 2 else "/"
    except Exception:
        path = "/"
    if path in {"/", "/health", "/healthz"}:
        body, status = OK, b"200 OK"
    else:
        body, status = NOT_FOUND, b"404 Not Found"
    writer.write(
        b"HTTP/1.1 " + status + b"\r\nContent-Type: text/plain\r\nContent-Length: "
        + str(len(body)).encode()
        + b"\r\nConnection: close\r\n\r\n"
        + body
    )
    try:
        await writer.drain()
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def start_health_server(port: int) -> asyncio.AbstractServer | None:
    try:
        server = await asyncio.start_server(_handle, "0.0.0.0", port)
    except OSError as exc:
        log.warning("Health HTTP server could not bind port %s: %s", port, exc)
        return None
    log.info("Health HTTP server listening on 0.0.0.0:%s (/health)", port)
    return server
