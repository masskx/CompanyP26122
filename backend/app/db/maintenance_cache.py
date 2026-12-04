"""Precomputed daily maintenance batches and their events (openGauss read model).

The main server stays authoritative for work orders. These tables let the frontend read a
finished analysis without running it on request, and let the main server verify the window,
data cutoff, watermark and rule/action/model versions of the batch it is consuming.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from app.db.pool import PgPool

BatchStatus = Literal["running", "ready", "partial", "failed"]
RiskType = Literal["detector", "backup_power", "general"]
HealthLevel = Literal["watch", "inspect", "insufficient_data"]


class CachedEvent(BaseModel):
    batch_id: str | None = None
    event_id: str = Field(min_length=1, max_length=64)
    site_id: str = Field(min_length=1, max_length=64)
    equipment_id: str = Field(min_length=1, max_length=64)
    risk_type: RiskType
    health_level: HealthLevel
    start_time: datetime
    end_time: datetime
    open_at_start: bool = False
    open_at_end: bool = False
    result: dict = Field(default_factory=dict)
    comparisons: dict | None = None
    updated_at: datetime


class BatchRecord(BaseModel):
    batch_id: str = Field(min_length=1, max_length=128)
    window_start: datetime
    window_end: datetime
    data_cutoff: datetime | None = None
    mqtt_watermark: str | None = None
    status: BatchStatus = "running"
    versions: dict | None = None
    error: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    events: list[CachedEvent] = Field(default_factory=list)


class MaintenanceCache(Protocol):
    async def ping(self) -> None: ...
    async def create_batch(self, batch: BatchRecord) -> BatchRecord: ...
    async def get_batch(self, batch_id: str, include_events: bool = True
                        ) -> BatchRecord | None: ...
    async def set_batch_status(self, batch_id: str, status: BatchStatus,
                               error: str | None = None,
                               completed_at: datetime | None = None) -> None: ...
    async def replace_events(self, batch_id: str, events: list[CachedEvent]) -> None: ...
    async def latest_batch(self, window_start: datetime | None = None,
                           window_end: datetime | None = None) -> BatchRecord | None: ...
    async def latest_any(self) -> BatchRecord | None: ...
    async def get_event(self, event_id: str, batch_id: str | None = None
                        ) -> CachedEvent | None: ...
    async def purge_before(self, cutoff: datetime) -> int: ...
    async def close(self) -> None: ...


def _event(row: dict) -> CachedEvent:
    return CachedEvent(
        batch_id=row.get("batch_id"), event_id=row["event_id"], site_id=row["site_id"],
        equipment_id=row["equipment_id"], risk_type=row["risk_type"],
        health_level=row["health_level"], start_time=row["start_time"],
        end_time=row["end_time"], open_at_start=row["open_at_start"],
        open_at_end=row["open_at_end"],
        result=json.loads(row["result_json"]) if row["result_json"] else {},
        comparisons=json.loads(row["comparisons_json"]) if row["comparisons_json"] else None,
        updated_at=row["updated_at"])


class MemoryMaintenanceCache:
    def __init__(self) -> None:
        self.batches: dict[str, BatchRecord] = {}

    async def ping(self) -> None:
        return None

    async def create_batch(self, batch: BatchRecord) -> BatchRecord:
        old = self.batches.get(batch.batch_id)
        if old is not None:
            return old
        self.batches[batch.batch_id] = batch.model_copy(deep=True)
        return batch

    async def get_batch(self, batch_id: str, include_events: bool = True
                        ) -> BatchRecord | None:
        batch = self.batches.get(batch_id)
        if batch is None:
            return None
        out = batch.model_copy(deep=True)
        if not include_events:
            out.events = []
        return out

    async def set_batch_status(self, batch_id: str, status: BatchStatus,
                               error: str | None = None,
                               completed_at: datetime | None = None) -> None:
        batch = self.batches.get(batch_id)
        if batch is None:
            return
        batch.status = status
        batch.error = error
        batch.completed_at = completed_at or (
            datetime.now(UTC) if status != "running" else None)

    async def replace_events(self, batch_id: str, events: list[CachedEvent]) -> None:
        batch = self.batches.get(batch_id)
        if batch is None:
            return
        batch.events = [e.model_copy(deep=True) for e in events]

    async def latest_batch(self, window_start: datetime | None = None,
                           window_end: datetime | None = None) -> BatchRecord | None:
        candidates = [b for b in self.batches.values() if b.status in ("ready", "partial")]
        if window_start is not None:
            candidates = [b for b in candidates if b.window_start == window_start]
        if window_end is not None:
            candidates = [b for b in candidates if b.window_end == window_end]
        if not candidates:
            return None
        return max(candidates, key=lambda b: b.created_at).model_copy(deep=True)

    async def latest_any(self) -> BatchRecord | None:
        if not self.batches:
            return None
        return max(self.batches.values(), key=lambda b: b.created_at).model_copy(deep=True)

    async def get_event(self, event_id: str, batch_id: str | None = None
                        ) -> CachedEvent | None:
        if batch_id is not None:
            batch = self.batches.get(batch_id)
            if batch is None:
                return None
            return next((e for e in batch.events if e.event_id == event_id), None)
        for batch in sorted(self.batches.values(), key=lambda b: b.created_at, reverse=True):
            if batch.status not in ("ready", "partial"):
                continue
            found = next((e for e in batch.events if e.event_id == event_id), None)
            if found is not None:
                return found.model_copy(update={"batch_id": batch.batch_id}, deep=True)
        return None

    async def purge_before(self, cutoff: datetime) -> int:
        old = [k for k, b in self.batches.items() if b.created_at < cutoff]
        for k in old:
            del self.batches[k]
        return len(old)

    async def close(self) -> None:
        return None


_BATCH_COLS = ("batch_id, window_start, window_end, data_cutoff, mqtt_watermark, status, "
               "versions, error, created_at, completed_at")
_EVENT_COLS = ("event_id, site_id, equipment_id, risk_type, health_level, start_time, "
               "end_time, open_at_start, open_at_end, result_json, comparisons_json, "
               "updated_at")


def _batch(row: dict, events: list[CachedEvent] | None = None) -> BatchRecord:
    return BatchRecord(
        batch_id=row["batch_id"], window_start=row["window_start"],
        window_end=row["window_end"], data_cutoff=row["data_cutoff"],
        mqtt_watermark=row["mqtt_watermark"], status=row["status"],
        versions=json.loads(row["versions"]) if row["versions"] else None,
        error=row["error"], created_at=row["created_at"], completed_at=row["completed_at"],
        events=events or [])


class PgMaintenanceCache:
    def __init__(self, pool: PgPool) -> None:
        self._pool = pool

    async def ping(self) -> None:
        async with await self._pool.connection() as conn:
            await conn.execute("SELECT 1 FROM maintenance_batch WHERE 1 = 0")

    async def create_batch(self, batch: BatchRecord) -> BatchRecord:
        existing = await self.get_batch(batch.batch_id)
        if existing is not None:
            return existing
        async with await self._pool.connection() as conn, conn.transaction():
            await conn.execute(
                f"INSERT INTO maintenance_batch ({_BATCH_COLS}) VALUES "
                f"({', '.join(['%s'] * 10)})",
                (batch.batch_id, batch.window_start, batch.window_end, batch.data_cutoff,
                 batch.mqtt_watermark, batch.status,
                 json.dumps(batch.versions, ensure_ascii=False) if batch.versions else None,
                 batch.error, batch.created_at, batch.completed_at))
        return batch

    async def get_batch(self, batch_id: str, include_events: bool = True
                        ) -> BatchRecord | None:
        async with await self._pool.connection() as conn:
            row = await (await conn.execute(
                f"SELECT {_BATCH_COLS} FROM maintenance_batch WHERE batch_id = %s",
                (batch_id,))).fetchone()
            if row is None:
                return None
            events: list[CachedEvent] = []
            if include_events:
                rows = await (await conn.execute(
                    f"SELECT batch_id, {_EVENT_COLS} FROM maintenance_event_cache "
                    "WHERE batch_id = %s ORDER BY start_time", (batch_id,))).fetchall()
                events = [_event(r) for r in rows]
        return _batch(row, events)

    async def set_batch_status(self, batch_id: str, status: BatchStatus,
                               error: str | None = None,
                               completed_at: datetime | None = None) -> None:
        done = completed_at or (datetime.now(UTC) if status != "running" else None)
        async with await self._pool.connection() as conn, conn.transaction():
            await conn.execute(
                "UPDATE maintenance_batch SET status = %s, error = %s, completed_at = %s "
                "WHERE batch_id = %s", (status, error, done, batch_id))

    async def replace_events(self, batch_id: str, events: list[CachedEvent]) -> None:
        async with await self._pool.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM maintenance_event_cache WHERE batch_id = %s",
                               (batch_id,))
            if not events:
                return
            async with conn.cursor() as cur:
                await cur.executemany(
                    f"INSERT INTO maintenance_event_cache (batch_id, {_EVENT_COLS}) VALUES "
                    f"({', '.join(['%s'] * 13)})",
                    [(batch_id, e.event_id, e.site_id, e.equipment_id, e.risk_type,
                      e.health_level, e.start_time, e.end_time, e.open_at_start,
                      e.open_at_end, json.dumps(e.result, ensure_ascii=False, default=str),
                      json.dumps(e.comparisons, ensure_ascii=False, default=str)
                      if e.comparisons else None, e.updated_at) for e in events])

    async def latest_batch(self, window_start: datetime | None = None,
                           window_end: datetime | None = None) -> BatchRecord | None:
        where = ["status IN ('ready', 'partial')"]
        params: list = []
        if window_start is not None:
            where.append("window_start = %s")
            params.append(window_start)
        if window_end is not None:
            where.append("window_end = %s")
            params.append(window_end)
        async with await self._pool.connection() as conn:
            row = await (await conn.execute(
                f"SELECT {_BATCH_COLS} FROM maintenance_batch WHERE {' AND '.join(where)} "
                "ORDER BY created_at DESC LIMIT 1", params)).fetchone()
        if row is None:
            return None
        return await self.get_batch(row["batch_id"])

    async def latest_any(self) -> BatchRecord | None:
        async with await self._pool.connection() as conn:
            row = await (await conn.execute(
                f"SELECT {_BATCH_COLS} FROM maintenance_batch "
                "ORDER BY created_at DESC LIMIT 1")).fetchone()
        if row is None:
            return None
        return await self.get_batch(row["batch_id"])

    async def get_event(self, event_id: str, batch_id: str | None = None
                        ) -> CachedEvent | None:
        if batch_id is not None:
            async with await self._pool.connection() as conn:
                row = await (await conn.execute(
                    f"SELECT batch_id, {_EVENT_COLS} FROM maintenance_event_cache "
                    "WHERE event_id = %s AND batch_id = %s", (event_id, batch_id))).fetchone()
            return _event(row) if row else None
        async with await self._pool.connection() as conn:
            row = await (await conn.execute(
                f"SELECT e.batch_id, {', '.join('e.' + c for c in _EVENT_COLS.split(', '))} "
                "FROM maintenance_event_cache e JOIN maintenance_batch b "
                "ON b.batch_id = e.batch_id "
                "WHERE e.event_id = %s AND b.status IN ('ready', 'partial') "
                "ORDER BY b.created_at DESC LIMIT 1", (event_id,))).fetchone()
        return _event(row) if row else None

    async def purge_before(self, cutoff: datetime) -> int:
        async with await self._pool.connection() as conn, conn.transaction():
            result = await conn.execute("DELETE FROM maintenance_batch WHERE created_at < %s",
                                        (cutoff,))
        return int(result.rowcount or 0)

    async def close(self) -> None:
        return None
