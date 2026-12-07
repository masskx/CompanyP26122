"""Turn rule/status intervals into events for the precomputed daily batch.

The pipeline is: read the window -> status runs -> merge nearby runs -> one event per
continuous problem. H1/H2/fault are device-reported statuses; numeric values are evidence
(comparisons), not the trigger.
"""

from __future__ import annotations

import calendar
import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.maintenance import rules
from app.maintenance.actions import ActionCatalog
from app.maintenance.detect import FAULT, H1, H2, OFFLINE
from app.maintenance.rules import Sample
from app.maintenance.schemas import Finding
from app.stations.model import UNITS, Metric, Station, StationDevice
from app.timeseries.iotdb import TimeSeriesStore

STATUS_NAMES = {H1: "H1报警", H2: "H2报警", FAULT: "设备故障", OFFLINE: "设备离线"}
STATUS_RULE = {H1: ("DETECTOR-DEVICE-ALARM", "detector.device_alarm", "watch"),
               H2: ("DETECTOR-DEVICE-ALARM", "detector.device_alarm", "inspect"),
               FAULT: ("DETECTOR-DEVICE-FAULT", "detector.device_fault", "inspect"),
               OFFLINE: ("DETECTOR-DEVICE-OFFLINE", "detector.device_offline", "inspect")}
SEVERITY_RANK = {"watch": 1, "inspect": 2, "insufficient_data": 0}
CODE_RANK = {H1: 1, H2: 2, FAULT: 3, OFFLINE: 4}


@dataclass
class EventCandidate:
    site_id: str
    equipment_id: str
    risk_type: str
    event_code: str
    rule_id: str
    code: str
    health_level: str
    status_code: int
    status_label: str
    start: datetime
    end: datetime
    metric: str = "status"
    key_metric: str = Metric.DOSE_RATE.value
    open_at_start: bool = False
    open_at_end: bool = False
    sub_intervals: list[dict] = field(default_factory=list)
    event_id: str | None = None
    result: dict | None = None
    comparisons: dict | None = None
    updated_at: datetime | None = None


def _shift_month(d: datetime, months: int) -> datetime:
    m = d.month - months
    y = d.year + (m - 1) // 12
    m = (m - 1) % 12 + 1
    return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))


def _shift_window(start: datetime, end: datetime, months: int) -> tuple[datetime, datetime]:
    a, b = _shift_month(start, months), _shift_month(end, months)
    if b <= a:  # month-end edge: keep the original duration
        b = a + (end - start)
    return a, b


def _ms(d: datetime) -> int:
    return int(d.timestamp() * 1000)


def event_id(site_id: str, equipment_id: str, code: str, start: datetime) -> str:
    raw = f"{site_id}:{equipment_id}:{code}:{_ms(start)}"
    if len(raw) <= 64:
        return raw
    digest = hashlib.sha1(raw.encode()).hexdigest()[:12]
    return f"{site_id[:12]}:{equipment_id[:12]}:{code[:8]}:{digest}"


def _best(a: EventCandidate, b: EventCandidate) -> EventCandidate:
    """The higher severity / more specific status wins for the merged event."""
    return b if (SEVERITY_RANK[b.health_level], CODE_RANK.get(b.status_code, 0)) > \
        (SEVERITY_RANK[a.health_level], CODE_RANK.get(a.status_code, 0)) else a


def merge_events(candidates: list[EventCandidate], gap_seconds: int) -> list[EventCandidate]:
    """Merge intervals on the same station/equipment/risk when the gap is short enough."""
    groups: dict[tuple, list[EventCandidate]] = {}
    for c in candidates:
        groups.setdefault((c.site_id, c.equipment_id, c.risk_type, c.event_code), []).append(c)
    gap = timedelta(seconds=gap_seconds)
    out: list[EventCandidate] = []
    for items in groups.values():
        items.sort(key=lambda x: x.start)
        cur = items[0]
        for nxt in items[1:]:
            if nxt.start - cur.end <= gap:
                best = _best(cur, nxt)
                cur = EventCandidate(
                    site_id=cur.site_id, equipment_id=cur.equipment_id,
                    risk_type=cur.risk_type, event_code=cur.event_code,
                    rule_id=best.rule_id, code=best.code, health_level=best.health_level,
                    status_code=best.status_code, status_label=best.status_label,
                    start=min(cur.start, nxt.start), end=max(cur.end, nxt.end),
                    open_at_start=cur.open_at_start or nxt.open_at_start,
                    open_at_end=cur.open_at_end or nxt.open_at_end,
                    sub_intervals=[*cur.sub_intervals, *nxt.sub_intervals])
            else:
                out.append(cur)
                cur = nxt
        out.append(cur)
    return sorted(out, key=lambda e: (e.start, e.site_id, e.equipment_id))


def _span_candidate(st: Station, dev: StationDevice, span: rules.Span) -> EventCandidate:
    code = int(span.level)
    rule_id, rule_code, severity = STATUS_RULE[code]
    event_code = "detector.offline" if code == OFFLINE else "detector.status"
    return EventCandidate(
        site_id=st.station_id, equipment_id=dev.device_id, risk_type="detector",
        event_code=event_code, rule_id=rule_id, code=rule_code,
        health_level=severity, status_code=code, status_label=STATUS_NAMES[code],
        start=span.start, end=span.end, open_at_start=span.open_at_start,
        open_at_end=span.open_at_end,
        sub_intervals=[{"start": span.start.isoformat(), "end": span.end.isoformat(),
                        "status": STATUS_NAMES[code]}])


async def detector_status_events(store: TimeSeriesStore, st: Station, start: datetime,
                                 end: datetime, s: Settings) -> list[EventCandidate]:
    out: list[EventCandidate] = []
    max_gap = timedelta(seconds=st.sampling_interval_s * s.analysis_gap_intervals)
    for dev in st.active_devices():
        points = await store.query(st.station_id, dev.device_id, Metric.STATUS.value,
                                   start, end)
        samples = [Sample(p.time, p.value) for p in points if p.value is not None]
        min_offline = max(1, s.event_offline_min_samples)
        if samples:
            spans = rules.runs(samples, {H1, H2, FAULT, OFFLINE}, max_gap=max_gap,
                               window_start=start, window_end=end)
            out.extend(_span_candidate(st, dev, sp) for sp in spans
                       if int(sp.level) != OFFLINE or len(sp.samples) >= min_offline)
        # comm=0 but the status stayed normal or is missing (an inconsistent/partial feed):
        # still make a communication-loss event, unless a status event already covers it.
        comm_points = await store.query(st.station_id, dev.device_id, Metric.COMM.value,
                                        start, end)
        comm = [Sample(p.time, p.value) for p in comm_points if p.value is not None]
        if not comm:
            continue
        for span in rules.runs(comm, {0}, max_gap=max_gap,
                               window_start=start, window_end=end):
            if len(span.samples) < min_offline:
                continue
            if any(not (span.end < ev.start or span.start > ev.end)
                   for ev in out if ev.site_id == st.station_id
                   and ev.equipment_id == dev.device_id):
                continue
            out.append(EventCandidate(
                site_id=st.station_id, equipment_id=dev.device_id, risk_type="detector",
                event_code="detector.communication_lost",
                rule_id="DETECTOR-COMM-LOST", code="detector.communication_lost",
                health_level="inspect", status_code=0, status_label="通信中断",
                start=span.start, end=span.end, metric=Metric.COMM.value,
                open_at_start=span.open_at_start, open_at_end=span.open_at_end,
                sub_intervals=[{"start": span.start.isoformat(), "end": span.end.isoformat(),
                                "status": "通信中断"}]))
    return out


async def backup_mains_events(store: TimeSeriesStore, st: Station, start: datetime,
                              end: datetime, s: Settings) -> list[EventCandidate]:
    """Intervals where ac_power is 0 (mains lost / battery supplying the load).

    Only the six stations with a monitored battery have this series. Voltage is evidence for
    the event (and for the Agent); it is not a fixed-threshold trigger.
    """
    if not st.has_backup_power or st.backup_power_id is None:
        return []
    max_gap = timedelta(seconds=st.sampling_interval_s * s.analysis_gap_intervals)
    points = await store.query(st.station_id, st.backup_power_id, Metric.AC_POWER.value,
                               start, end)
    samples = [Sample(p.time, p.value) for p in points if p.value is not None]
    if not samples:
        return []
    out: list[EventCandidate] = []
    for span in rules.runs(samples, {0}, max_gap=max_gap,
                           window_start=start, window_end=end):
        out.append(EventCandidate(
            site_id=st.station_id, equipment_id=st.backup_power_id, risk_type="backup_power",
            event_code="backup.mains_lost", rule_id="BACKUP-ON-BATTERY",
            code="backup.mains_lost", health_level="watch", status_code=0,
            status_label="市电丢失", start=span.start, end=span.end,
            key_metric=Metric.BATTERY_VOLTAGE.value, open_at_start=span.open_at_start,
            open_at_end=span.open_at_end,
            sub_intervals=[{"start": span.start.isoformat(), "end": span.end.isoformat(),
                            "status": "市电丢失"}]))
    return out


async def _period_stats(store: TimeSeriesStore, site: str, device: str, metric: str,
                        start: datetime, end: datetime) -> dict | None:
    interval = max(1, int((end - start).total_seconds()))
    try:
        buckets = await store.aggregate(site, device, metric, start, end, interval)
    except Exception:
        return None
    if not buckets:
        return None
    counts = [b.count for b in buckets if b.count]
    if not counts:
        return None
    mean = sum((b.avg or 0.0) * b.count for b in buckets if b.count) / sum(counts)
    return {"start": start.isoformat(), "end": end.isoformat(),
            "mean": round(mean, 4),
            "min": round(min(b.min for b in buckets if b.min is not None), 4)
            if any(b.min is not None for b in buckets) else None,
            "max": round(max(b.max for b in buckets if b.max is not None), 4)
            if any(b.max is not None for b in buckets) else None,
            "count": sum(counts)}


async def comparisons_for_event(store: TimeSeriesStore, ev: EventCandidate) -> dict:
    """Same interval last month / last year for the event's key metric."""
    metric = ev.key_metric
    cur = await _period_stats(store, ev.site_id, ev.equipment_id, metric, ev.start, ev.end)
    lm_start, lm_end = _shift_window(ev.start, ev.end, 1)
    ly_start, ly_end = _shift_window(ev.start, ev.end, 12)
    lm = await _period_stats(store, ev.site_id, ev.equipment_id, metric, lm_start, lm_end)
    ly = await _period_stats(store, ev.site_id, ev.equipment_id, metric, ly_start, ly_end)

    def pct(a: dict | None, b: dict | None) -> float | None:
        if not a or not b or not b.get("mean"):
            return None
        return round((a["mean"] - b["mean"]) / b["mean"] * 100, 1)

    try:
        unit = UNITS.get(Metric(metric))
    except ValueError:
        unit = None
    return {"metric": metric, "unit": unit,
            "current": cur, "last_month": lm, "last_year": ly,
            "change_percent": {"last_month": pct(cur, lm), "last_year": pct(cur, ly)}}


def build_event(st: Station, ev: EventCandidate, tz, catalog: ActionCatalog | None
                ) -> EventCandidate:
    finding = Finding(
        rule_id=ev.rule_id, code=ev.code, severity=ev.health_level,  # type: ignore[arg-type]
        metric=ev.metric, observed=float(ev.status_code),
        window=f"{ev.start.astimezone(tz).isoformat(timespec='seconds')}/"
               f"{ev.end.astimezone(tz).isoformat(timespec='seconds')}",
        message=f"{st.station_id} {ev.equipment_id} 在 "
                f"{ev.start.astimezone(tz):%m-%d %H:%M}—{ev.end.astimezone(tz):%H:%M} "
                f"持续 {ev.status_label}",
        source_refs=[f"ts:{ev.site_id}:{ev.equipment_id}:{ev.metric}:"
                     f"{ev.start.astimezone(tz):%m-%d %H:%M}/"
                     f"{ev.end.astimezone(tz):%H:%M}"])
    candidates = catalog.candidates([finding]) if catalog else []
    actions = catalog.build(candidates) if catalog else []
    duration = max(0, int((ev.end - ev.start).total_seconds()))
    ev.event_id = event_id(ev.site_id, ev.equipment_id, ev.event_code, ev.start)
    ev.updated_at = datetime.now(UTC)
    ev.result = {
        "event_id": ev.event_id,
        "event_code": ev.event_code,
        "site_id": ev.site_id,
        "equipment_id": ev.equipment_id,
        "risk_type": ev.risk_type,
        "rule_id": ev.rule_id,
        "code": ev.code,
        "health_level": ev.health_level,
        "status": ev.status_label,
        "start": ev.start.isoformat(),
        "end": ev.end.isoformat(),
        "duration_seconds": duration,
        "open_at_start": ev.open_at_start,
        "open_at_end": ev.open_at_end,
        "sub_intervals": ev.sub_intervals,
        "summary": finding.message,
        "findings": [finding.model_dump(mode="json")],
        "actions": [a.model_dump(mode="json") for a in actions],
        "limitations": [],
    }
    return ev


def build_backup_event(st: Station, ev: EventCandidate, tz, catalog: ActionCatalog | None
                       ) -> EventCandidate:
    finding = Finding(
        rule_id=ev.rule_id, code=ev.code, severity="watch", metric="ac_power", observed=0.0,
        window=f"{ev.start.astimezone(tz).isoformat(timespec='seconds')}/"
               f"{ev.end.astimezone(tz).isoformat(timespec='seconds')}",
        message=f"{st.station_id} 市电丢失，蓄电池供电 "
                f"{ev.start.astimezone(tz):%m-%d %H:%M}—{ev.end.astimezone(tz):%H:%M}",
        source_refs=[f"ts:{ev.site_id}:{ev.equipment_id}:ac_power:"
                     f"{ev.start.astimezone(tz):%m-%d %H:%M}/"
                     f"{ev.end.astimezone(tz):%H:%M}"])
    candidates = catalog.candidates([finding]) if catalog else []
    actions = catalog.build(candidates) if catalog else []
    duration = max(0, int((ev.end - ev.start).total_seconds()))
    ev.event_id = event_id(ev.site_id, ev.equipment_id, ev.event_code, ev.start)
    ev.updated_at = datetime.now(UTC)
    ev.result = {
        "event_id": ev.event_id, "event_code": ev.event_code,
        "site_id": ev.site_id, "equipment_id": ev.equipment_id,
        "risk_type": ev.risk_type, "rule_id": ev.rule_id, "code": ev.code,
        "health_level": ev.health_level, "status": ev.status_label,
        "start": ev.start.isoformat(), "end": ev.end.isoformat(),
        "duration_seconds": duration, "open_at_start": ev.open_at_start,
        "open_at_end": ev.open_at_end, "sub_intervals": ev.sub_intervals,
        "summary": finding.message, "findings": [finding.model_dump(mode="json")],
        "actions": [a.model_dump(mode="json") for a in actions], "limitations": [],
    }
    return ev
