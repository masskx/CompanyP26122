"""Read-only access to precomputed daily maintenance batches (frontend + main server)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from app.db.maintenance_cache import BatchRecord, CachedEvent
from app.deps import Resources, get_resources
from app.maintenance.events import _shift_window

router = APIRouter(prefix="/maintenance", tags=["maintenance"])


def _optional_dt(value: str | None) -> datetime | None:
    """Empty query values from generated clients mean “not supplied”."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(422, f"invalid datetime: {value}") from exc
    if parsed.tzinfo is None:
        raise HTTPException(422, "datetime must include a time zone")
    return parsed


def _iso(value: datetime) -> str:
    """All read API timestamps use UTC; the frontend converts to the local display zone."""
    return value.astimezone(UTC).isoformat()


def _work_order_out(wo) -> dict | None:
    """A read-only snapshot of the main server's work-order copy for an event."""
    if wo is None:
        return None
    review = wo.review
    return {"status": wo.status,
            "review_outcome": review.outcome if review else None,
            "reviewed_at": _iso(review.reviewed_at) if review else None,
            "archived_at": _iso(review.archived_at) if review and review.archived_at else None,
            "updated_at": _iso(wo.updated_at) if wo.updated_at else None,
            "received_at": _iso(wo.received_at) if wo.received_at else None}


async def _work_order_state(r: Resources, event_id: str) -> dict | None:
    try:
        return _work_order_out(await r.work_orders.get(event_id))
    except Exception:
        return None


async def _work_order_states(r: Resources, event_ids: list[str]) -> dict[str, dict | None]:
    """Batch variant for list endpoints: one work-order query per request, not per event."""
    unique = list(dict.fromkeys(event_ids))
    if not unique:
        return {}
    try:
        work_orders = await r.work_orders.get_many(unique)
    except Exception:
        return {event_id: None for event_id in unique}
    return {event_id: _work_order_out(work_orders.get(event_id)) for event_id in unique}


def _handled(state: dict | None) -> bool:
    return bool(state and (state.get("status") == "confirmed"
                           or state.get("review_outcome")
                           or state.get("archived_at")))


def _event_out(event: CachedEvent, work_order: dict | None = None) -> dict:
    return {**event.result, "batch_id": event.batch_id, "event_id": event.event_id,
            "site_id": event.site_id, "equipment_id": event.equipment_id,
            "risk_type": event.risk_type, "health_level": event.health_level,
            "start": _iso(event.start_time), "end": _iso(event.end_time),
            "open_at_start": event.open_at_start, "open_at_end": event.open_at_end,
            "comparisons": event.comparisons, "work_order": work_order}


async def _batch_out(r: Resources, batch: BatchRecord, site_id: str | None = None,
                     include_handled: bool = False) -> dict:
    selected = [e for e in batch.events if site_id is None or e.site_id == site_id]
    states = await _work_order_states(r, [e.event_id for e in selected])
    events = []
    for event in selected:
        state = states.get(event.event_id)
        if include_handled or not _handled(state):
            events.append(_event_out(event, state))
    return {"batch_id": batch.batch_id,
            "window": {"start": _iso(batch.window_start), "end": _iso(batch.window_end)},
            "data_cutoff": _iso(batch.data_cutoff) if batch.data_cutoff else None,
            "mqtt_watermark": batch.mqtt_watermark, "status": batch.status,
            "versions": batch.versions, "error": batch.error,
            "created_at": _iso(batch.created_at),
            "completed_at": _iso(batch.completed_at) if batch.completed_at else None,
            "is_stale": False, "events": events}


@router.get("/batches/latest")
async def latest_batch(site_id: str | None = None,
                       window_start: str | None = Query(None),
                       window_end: str | None = Query(None),
                       allow_stale: bool = Query(False),
                       include_handled: bool = Query(False),
                       r: Resources = Depends(get_resources)):
    """Newest ready/partial batch. A requested window that does not match gives 409
    `batch_stale` unless `allow_stale=true`."""
    site_id = site_id or None
    window_start = _optional_dt(window_start)
    window_end = _optional_dt(window_end)
    batch = await r.maintenance_cache.latest_batch()
    latest_any = await r.maintenance_cache.latest_any()
    newer_attempt = latest_any is not None and \
        (batch is None or latest_any.created_at > batch.created_at) and \
        latest_any.status in ("running", "failed")
    if newer_attempt and (not allow_stale or batch is None):
        return JSONResponse(status_code=503, content={
            "code": "batch_failed" if latest_any.status == "failed" else "batch_running",
            "retryable": True,
            "latest_attempt": {"batch_id": latest_any.batch_id,
                               "status": latest_any.status,
                               "error": latest_any.error,
                               "created_at": _iso(latest_any.created_at)},
            "last_ready_batch_id": batch.batch_id if batch else None})
    if batch is None:
        raise HTTPException(404, detail={"code": "batch_not_ready",
                                         "message": "no completed maintenance batch yet"})
    mismatch = ((window_start is not None and batch.window_start != window_start) or
                (window_end is not None and batch.window_end != window_end))
    if mismatch and not allow_stale:
        return JSONResponse(status_code=409, content={
            "code": "batch_stale", "retryable": True,
            "requested": {"start": _iso(window_start) if window_start else None,
                          "end": _iso(window_end) if window_end else None},
            "available": {"batch_id": batch.batch_id,
                          "start": _iso(batch.window_start),
                          "end": _iso(batch.window_end),
                          "status": batch.status}})
    out = await _batch_out(r, batch, site_id, include_handled)
    out["is_stale"] = mismatch or newer_attempt
    if latest_any is not None and latest_any.batch_id != batch.batch_id:
        out["latest_attempt"] = {"batch_id": latest_any.batch_id,
                                 "status": latest_any.status,
                                 "error": latest_any.error,
                                 "created_at": _iso(latest_any.created_at)}
    return out


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: str, site_id: str | None = None,
                    include_handled: bool = Query(False),
                    r: Resources = Depends(get_resources)):
    site_id = site_id or None
    batch = await r.maintenance_cache.get_batch(batch_id)
    if batch is None:
        raise HTTPException(404, detail={"code": "batch_not_found", "batch_id": batch_id})
    return await _batch_out(r, batch, site_id, include_handled)


async def _series(r: Resources, site: str, equipment: str, start: datetime,
                  end: datetime, interval: int,
                  incident: tuple[datetime, datetime] | None = None) -> list[dict] | None:
    try:
        buckets = await r.timeseries.aggregate(site, equipment, "dose_rate", start, end,
                                               interval)
    except Exception:
        return None
    step = timedelta(seconds=interval)
    return [{"time": _iso(b.time), "avg": b.avg, "min": b.min, "max": b.max,
             "count": b.count,
             "in_incident": bool(incident and b.time < incident[1]
                                 and b.time + step > incident[0])}
            for b in buckets]


@router.get("/events")
async def list_events(batch_id: str | None = None, site_id: str | None = None,
                      start: str | None = Query(None), end: str | None = Query(None),
                      limit: int = Query(200, ge=1, le=1000),
                      offset: int = Query(0, ge=0),
                      include_handled: bool = Query(False),
                      r: Resources = Depends(get_resources)):
    """Event list for the monitoring page (no curves; use /events/{event_id} for detail)."""
    site_id = site_id or None
    start = _optional_dt(start)
    end = _optional_dt(end)
    batch = await r.maintenance_cache.get_batch(batch_id) if batch_id \
        else await r.maintenance_cache.latest_batch()
    if batch is None:
        raise HTTPException(404, detail={"code": "batch_not_found" if batch_id
                                         else "batch_not_ready"})
    selected = [e for e in batch.events
                if (site_id is None or e.site_id == site_id)
                and (start is None or e.end_time >= start)
                and (end is None or e.start_time <= end)]
    states = await _work_order_states(r, [e.event_id for e in selected])
    events = []
    for event in selected:
        state = states.get(event.event_id)
        if include_handled or not _handled(state):
            events.append((event, state))
    events.sort(key=lambda pair: pair[0].start_time, reverse=True)
    page = events[offset:offset + limit]
    return {"batch_id": batch.batch_id,
            "window": {"start": _iso(batch.window_start),
                       "end": _iso(batch.window_end)},
            "status": batch.status, "total": len(events),
            "events": [_event_out(e, state) for e, state in page]}


@router.get("/events/{event_id}")
async def get_event(event_id: str, r: Resources = Depends(get_resources)):
    """One event plus aggregated 24h context and incident curves (5 min / 1 min buckets)."""
    event = await r.maintenance_cache.get_event(event_id)
    if event is None:
        raise HTTPException(404, detail={"code": "event_not_found", "event_id": event_id})
    out = _event_out(event, await _work_order_state(r, event.event_id))
    out["context_series"] = None
    out["incident_series"] = None
    out["comparison_series"] = None
    out["comparison_windows"] = None
    if event.risk_type == "detector":
        incident = (event.start_time, event.end_time)
        batch = await r.maintenance_cache.get_batch(event.batch_id) \
            if event.batch_id else None
        if batch is not None:
            out["context_series"] = await _series(
                r, event.site_id, event.equipment_id, batch.window_start, batch.window_end,
                300, incident=incident)
        out["incident_series"] = await _series(
            r, event.site_id, event.equipment_id, event.start_time, event.end_time, 60,
            incident=incident)
        if batch is not None:
            windows: dict[str, dict] = {}
            series: dict[str, dict] = {}
            for name, months in (("last_month", 1), ("last_year", 12)):
                ctx_start, ctx_end = _shift_window(batch.window_start, batch.window_end,
                                                   months)
                ev_start, ev_end = _shift_window(event.start_time, event.end_time, months)
                windows[name] = {"context_start": _iso(ctx_start),
                                 "context_end": _iso(ctx_end),
                                 "incident_start": _iso(ev_start),
                                 "incident_end": _iso(ev_end)}
                series[name] = {
                    "context": await _series(
                        r, event.site_id, event.equipment_id, ctx_start, ctx_end, 300,
                        incident=(ev_start, ev_end)),
                    "incident": await _series(
                        r, event.site_id, event.equipment_id, ev_start, ev_end, 60,
                        incident=(ev_start, ev_end)),
                }
            out["comparison_series"] = series
            out["comparison_windows"] = windows
    return out
