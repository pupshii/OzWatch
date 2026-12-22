"""HTTP API.

GET /api/layers                     layer metadata, attribution and live status
GET /api/layers/{key}/features      current GeoJSON FeatureCollection (optional ?bbox=w,s,e,n)
GET /api/stream                     Server-Sent Events: live deltas + status changes
GET /api/analytics                  analytics panel data (needs PostgreSQL; cached 60 s)
GET /health                         per-connector health, for humans and uptime checks
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.store import BBox
from app.transit_lines import lines_geojson

router = APIRouter()

KEEPALIVE_SECONDS = 15


def _runtime(request: Request):
    return request.app.state.runtime


@router.get("/api/layers")
async def list_layers(request: Request):
    rt = _runtime(request)
    return [{**asdict(p.connector.info), "status": p.status.as_dict()} for p in rt.workers.values()]


@router.get("/api/layers/{key}/features")
async def layer_features(
    request: Request, key: str, bbox: str | None = Query(None, description="west,south,east,north")
):
    rt = _runtime(request)
    if key not in rt.workers:
        raise HTTPException(404, f"unknown layer '{key}'")
    box = _parse_bbox(bbox) if bbox else None
    features = await rt.store.get_layer(key, box)
    return {"type": "FeatureCollection", "features": [f.to_geojson() for f in features]}


@router.get("/api/stream")
async def stream(request: Request):
    rt = _runtime(request)
    queue = rt.broadcaster.subscribe()

    async def events():
        try:
            yield "retry: 5000\n\n"  # tell the browser how long to wait before reconnecting
            while rt.broadcaster.is_subscribed(queue):
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_SECONDS)
                except TimeoutError:
                    yield ": keepalive\n\n"  # comment line keeps proxies from closing idle streams
                    continue
                yield f"data: {json.dumps(msg, default=str)}\n\n"
        finally:
            rt.broadcaster.unsubscribe(queue)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/api/site")
async def site(request: Request):
    """Details for the About card. Links are only passed through if they are https."""
    s = request.app.state.settings
    https = lambda u: u if u.startswith("https://") else None  # noqa: E731
    return {
        "author": s.site_author.strip() or None,
        "linkedin": https(s.site_linkedin_url.strip()),
        "github": https(s.site_github_url.strip()),
        "url": s.site_url or None,
    }


@router.get("/api/lines")
async def transit_lines(request: Request):
    """Train, metro and light rail line shapes (GeoJSON). Rebuilt weekly; cached here 10 min."""
    rt = _runtime(request)
    headers = {"Cache-Control": "public, max-age=3600"}
    if rt.lines is None:
        return JSONResponse({"type": "FeatureCollection", "features": []}, headers=headers)
    cache = rt.lines_cache
    if not cache or time.monotonic() - cache["at"] > 600:
        cache.update(at=time.monotonic(), body=await lines_geojson(rt.store.pool))
    return JSONResponse(cache["body"], headers=headers)


@router.get("/api/analytics")
async def analytics(request: Request):
    return await _runtime(request).analytics.get()


@router.get("/health")
async def health(request: Request):
    rt = _runtime(request)
    connectors = [p.status.as_dict() for p in rt.workers.values()]
    states = {c["state"] for c in connectors}
    overall = "ok" if states <= {"ok"} else ("error" if states == {"error"} else "degraded")
    return {
        "status": overall,
        "transit_lines": rt.lines.status.as_dict() if rt.lines else {"state": "disabled"},
        "activity_last_snapshot": (
            rt.activity.last_snapshot.isoformat() if rt.activity and rt.activity.last_snapshot else None
        ),
        "store": type(rt.store).__name__,
        "sse_clients": rt.broadcaster.subscriber_count,
        "connectors": connectors,
    }


def _parse_bbox(raw: str) -> BBox:
    try:
        west, south, east, north = (float(x) for x in raw.split(","))
    except ValueError as exc:
        raise HTTPException(422, "bbox must be 'west,south,east,north'") from exc
    if not (west < east and south < north):
        raise HTTPException(422, "bbox must have west<east and south<north")
    return BBox(west, south, east, north)
