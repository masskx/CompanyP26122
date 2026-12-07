"""Daily precomputed batch: status intervals -> merged events -> openGauss cache.

Phase 1 covers detector status events (H1/H2/fault). Backup/battery and sampler events are
added on top of the same pipeline; this module keeps the batch/cache contract stable.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import Settings
from app.db.maintenance_cache import BatchRecord, CachedEvent, MaintenanceCache
from app.maintenance.actions import ActionCatalog
from app.maintenance.battery import BatteryAnalyst
from app.maintenance.events import (
    backup_mains_events,
    build_backup_event,
    build_event,
    comparisons_for_event,
    detector_status_events,
    merge_events,
)
from app.maintenance.narrator import OFFLINE_SAFE_SYSTEM, OFFLINE_SYSTEM, InvalidNarration, Narrator
from app.maintenance.schemas import Finding
from app.stations.store import StationStore
from app.timeseries.iotdb import TimeSeriesStore

logger = logging.getLogger(__name__)


def previous_day_window(tz: ZoneInfo, day: date | None = None) -> tuple[datetime, datetime]:
    """UTC start/end of the previous natural day in `tz` (or of `day`)."""
    today = datetime.now(tz).date()
    target = day if day is not None else today - timedelta(days=1)
    start_local = datetime.combine(target, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def make_batch_id(start: datetime, end: datetime, data_cutoff: datetime | None,
                  watermark: str | None, versions: dict | None) -> str:
    digest = hashlib.sha1(json.dumps(versions or {}, sort_keys=True, ensure_ascii=False)
                          .encode()).hexdigest()[:8]
    cut = data_cutoff.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ") if data_cutoff else "na"
    return (f"{start.astimezone(UTC):%Y%m%dT%H%M%SZ}-"
            f"{end.astimezone(UTC):%Y%m%dT%H%M%SZ}-{cut}-{watermark or 'na'}-{digest}")


class BatchService:
    def __init__(self, settings: Settings, stations: StationStore, store: TimeSeriesStore,
                 cache: MaintenanceCache, catalog: ActionCatalog | None = None,
                 battery_analyst: BatteryAnalyst | None = None,
                 narrator: Narrator | None = None) -> None:
        self.s = settings
        self.stations = stations
        self.store = store
        self.cache = cache
        self.tz = ZoneInfo(settings.analysis_timezone)
        self.catalog = catalog or ActionCatalog.load(
            Path(settings.maintenance_action_catalog_path))
        self.battery_analyst = battery_analyst
        self.narrator = narrator

    async def _judge_battery(self, st, ev) -> None:
        """Let the Agent upgrade a mains-loss event when the voltage history looks abnormal.
        No fixed voltage thresholds; the model only sees aggregated evidence."""
        if self.battery_analyst is None or ev.result is None or ev.comparisons is None:
            return
        trend = None
        try:
            points = await self.store.query(ev.site_id, ev.equipment_id, "battery_voltage",
                                            ev.start, ev.end)
            values = [p.value for p in points if p.value is not None]
            if len(values) >= 2:
                hours = max((ev.end - ev.start).total_seconds() / 3600, 1 / 60)
                trend = {"first": round(values[0], 3), "last": round(values[-1], 3),
                         "change": round(values[-1] - values[0], 3),
                         "per_hour": round((values[-1] - values[0]) / hours, 3)}
        except Exception:
            trend = None
        ev.result["voltage_trend"] = trend
        current = ev.comparisons.get("current")
        if not current or current.get("mean") is None:
            ev.result.setdefault("limitations", []).append(
                {"code": "battery.voltage_missing",
                 "text": "事件区间内没有可用的蓄电池电压数据",
                 "affects": "无法让模型结合电压历史判断备电状态"})
            return
        candidates = self.catalog.rules.get(ev.code, [])
        if not candidates:
            return
        evidence = {
            "site_id": ev.site_id, "equipment_id": ev.equipment_id,
            "window": {"start": ev.start.isoformat(), "end": ev.end.isoformat()},
            "duration_minutes": round((ev.end - ev.start).total_seconds() / 60),
            "voltage_unit": ev.comparisons.get("unit"),
            "current": current,
            "last_month": ev.comparisons.get("last_month"),
            "last_year": ev.comparisons.get("last_year"),
            "change_percent": ev.comparisons.get("change_percent"),
            "voltage_trend": trend,
        }
        verdict = await self.battery_analyst.judge(evidence, candidates)
        if verdict is None:
            return
        ev.result["battery_judgement"] = verdict
        if not verdict.get("anomaly"):
            return
        severity = verdict.get("severity") or "watch"
        action = verdict.get("primary_action")
        reason = verdict.get("reason") or "电压趋势与历史同期相比异常"
        finding = Finding(
            rule_id="BACKUP-VOLTAGE-TREND", code="backup.voltage_trend", severity=severity,
            metric="battery_voltage", observed=current.get("mean"),
            window=f"{ev.start.astimezone(self.tz).isoformat(timespec='seconds')}/"
                   f"{ev.end.astimezone(self.tz).isoformat(timespec='seconds')}",
            message=reason,
            source_refs=[f"ts:{ev.site_id}:{ev.equipment_id}:battery_voltage:"
                         f"{ev.start.astimezone(self.tz):%m-%d %H:%M}/"
                         f"{ev.end.astimezone(self.tz):%H:%M}"])
        ev.result.setdefault("findings", []).append(finding.model_dump(mode="json"))
        ev.health_level = "inspect" if severity == "inspect" else "watch"
        ev.result["health_level"] = ev.health_level
        codes = [action, *(c for c in candidates if c != action)]
        ev.result["actions"] = [
            a.model_dump(mode="json") for a in self.catalog.build(codes)]
        ev.result["summary"] = f"{ev.result.get('summary', '')}；{reason}".strip("；")

    async def _explain_event(self, ev) -> None:
        """Every cached event gets an explanation. Use the narrator when available; on any
        model/validation failure fall back to a deterministic template and mark the source."""
        result = ev.result
        if result is None:
            return
        actions = result.get("actions") or []
        candidates = [a.get("action_code") for a in actions if a.get("action_code")]
        findings = result.get("findings") or []
        level_label = {"watch": "需关注", "inspect": "建议检修"}.get(ev.health_level, "")
        duration_s = round((ev.end - ev.start).total_seconds())
        duration_min = round(duration_s / 60)
        evidence = {
            "site_id": ev.site_id, "equipment_id": ev.equipment_id,
            "risk_type": ev.risk_type, "event_kind": result.get("event_code") or ev.risk_type,
            "status": result.get("status"),
            "health_level": ev.health_level, "health_level_label": level_label,
            "start": ev.start.isoformat(), "end": ev.end.isoformat(),
            "start_local": ev.start.astimezone(self.tz).isoformat(),
            "end_local": ev.end.astimezone(self.tz).isoformat(),
            "duration_seconds": duration_s,
            "duration_minutes": duration_min,
            "summary": result.get("summary") or "",
            "findings": [{k: v for k, v in f.items() if k != "source_refs"}
                         for f in findings],
            "limitations": result.get("limitations") or [],
            "comparisons": result.get("comparisons") or ev.comparisons,
            "voltage_trend": result.get("voltage_trend"),
            "battery_judgement": result.get("battery_judgement"),
            "candidate_actions": [{"action_code": a.get("action_code"),
                                   "text": a.get("text")}
                                  for a in actions if a.get("action_code")],
        }
        explanation, source = None, "template"
        if self.narrator is not None and self.s.maintenance_use_llm and candidates:
            offline = result.get("event_code") in ("detector.offline",
                                                   "detector.communication_lost")
            try:
                explanation, primary, _ = await self.narrator.narrate(
                    evidence, candidates, system=OFFLINE_SYSTEM if offline else None)
                source = "model"
                if primary:
                    actions.sort(key=lambda a: 0 if a.get("action_code") == primary else 1)
                    result["actions"] = actions
            except InvalidNarration as exc:
                logger.info("batch event %s: template explanation (%s)", ev.event_id, exc)
                if offline:
                    try:
                        explanation, primary, _ = await self.narrator.narrate(
                            evidence, candidates, system=OFFLINE_SAFE_SYSTEM)
                        source = "model"
                        if primary:
                            actions.sort(key=lambda a: 0 if a.get("action_code") == primary
                                         else 1)
                            result["actions"] = actions
                    except InvalidNarration as safe_exc:
                        logger.info("batch event %s: safe offline explanation failed (%s)",
                                    ev.event_id, safe_exc)
            except Exception as exc:
                logger.warning("batch event %s: narrator failed (%s)", ev.event_id, exc)
        if not explanation:
            summary = result.get("summary") or f"{ev.site_id} {ev.equipment_id} " \
                                                f"{result.get('status') or ''}"
            advice = f"建议优先{actions[0].get('text')}。" if actions else ""
            explanation = f"{summary}。{advice}".strip()
        result["explanation"] = explanation[:self.s.maintenance_narrator_max_chars]
        result["explanation_source"] = source

    async def run_window(self, start: datetime, end: datetime, *,
                         data_cutoff: datetime | None = None, mqtt_watermark: str | None = None,
                         versions: dict | None = None, site_id: str | None = None,
                         force: bool = False) -> BatchRecord:
        versions = versions or {
            "rule_set": self.s.maintenance_rule_set_version,
            "action_catalog": self.catalog.version,
            "prompt": self.s.maintenance_narrator_prompt_version,
            "model": self.s.llm_model_name or "none",
        }
        cutoff = data_cutoff or end
        batch_id = make_batch_id(start, end, cutoff, mqtt_watermark, versions)
        existing = await self.cache.get_batch(batch_id)
        if existing is not None and existing.status in ("running", "ready", "partial") \
                and not force:
            logger.info("batch %s already %s; returning it", batch_id, existing.status)
            return existing
        if existing is not None and existing.status == "running" and force:
            logger.info("batch %s is already running; returning it", batch_id)
            return existing

        batch = BatchRecord(
            batch_id=batch_id, window_start=start, window_end=end, data_cutoff=cutoff,
            mqtt_watermark=mqtt_watermark, status="running", versions=versions,
            created_at=datetime.now(UTC))
        if existing is None:
            await self.cache.create_batch(batch)
        else:
            await self.cache.set_batch_status(batch_id, "running")

        # An event that crossed the previous window boundary must keep its event_id (and thus
        # its work order) instead of looking like a new event starting at 00:00.
        prior_start = start - (end - start)
        prior = await self.cache.latest_batch(prior_start, start)
        prior_open: dict[tuple[str, str, str], CachedEvent] = {}
        if prior is not None:
            for pe in prior.events:
                if pe.open_at_end:
                    event_code = pe.result.get("event_code") or pe.risk_type
                    prior_open[(pe.site_id, pe.equipment_id, event_code)] = pe

        events: list[CachedEvent] = []
        errors: list[dict] = []
        try:
            for st in await self.stations.all():
                if site_id is not None and st.station_id != site_id:
                    continue
                try:
                    candidates = await detector_status_events(self.store, st, start, end, self.s)
                    if st.has_backup_power:
                        candidates += await backup_mains_events(self.store, st, start, end, self.s)
                    merged = merge_events(candidates, self.s.event_merge_gap_seconds)
                    for ev in merged:
                        if ev.open_at_start:
                            pe = prior_open.get((ev.site_id, ev.equipment_id, ev.event_code))
                            if pe is not None and pe.end_time >= start - timedelta(
                                    seconds=self.s.event_merge_gap_seconds):
                                ev.start = min(ev.start, pe.start_time)
                                ev.sub_intervals = [
                                    *(pe.result.get("sub_intervals") or []),
                                    *ev.sub_intervals]
                        if ev.risk_type == "backup_power":
                            build_backup_event(st, ev, self.tz, self.catalog)
                        else:
                            build_event(st, ev, self.tz, self.catalog)
                        ev.comparisons = await comparisons_for_event(self.store, ev)
                        if ev.result is not None and ev.risk_type == "backup_power":
                            ev.result["voltage"] = (ev.comparisons or {}).get("current")
                            await self._judge_battery(st, ev)
                        await self._explain_event(ev)
                        events.append(CachedEvent(
                            batch_id=batch_id, event_id=ev.event_id or "",
                            site_id=ev.site_id, equipment_id=ev.equipment_id,
                            risk_type=ev.risk_type, health_level=ev.health_level,  # type: ignore[arg-type]
                            start_time=ev.start, end_time=ev.end,
                            open_at_start=ev.open_at_start, open_at_end=ev.open_at_end,
                            result=ev.result or {}, comparisons=ev.comparisons,
                            updated_at=ev.updated_at or datetime.now(UTC)))
                except Exception as exc:
                    logger.exception("batch %s station %s failed", batch_id, st.station_id)
                    errors.append({"site_id": st.station_id, "code": "station_failed",
                                   "message": f"{type(exc).__name__}: {exc}"[:300]})

            if len(events) > self.s.maintenance_batch_max_events:
                errors.append({"site_id": None, "code": "event_limit",
                               "message": f"kept {self.s.maintenance_batch_max_events} of "
                                          f"{len(events)} events"})
                events = events[:self.s.maintenance_batch_max_events]

            await self.cache.replace_events(batch_id, events)
            status = "partial" if errors else "ready"
            error = json.dumps(errors, ensure_ascii=False) if errors else None
            await self.cache.set_batch_status(batch_id, status, error)
            try:
                cutoff = datetime.now(UTC) - timedelta(
                    days=self.s.maintenance_batch_retention_days)
                await self.cache.purge_before(cutoff)
            except Exception:
                logger.warning("old maintenance batches could not be purged", exc_info=True)
            return (await self.cache.get_batch(batch_id)) or batch
        except Exception as exc:
            logger.exception("batch %s failed", batch_id)
            await self.cache.set_batch_status(batch_id, "failed",
                                              f"{type(exc).__name__}: {exc}"[:2000])
            return (await self.cache.get_batch(batch_id)) or batch
