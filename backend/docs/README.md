# Backend documentation

| Document | Scope |
| --- | --- |
| [maintenance-batch.md](maintenance-batch.md) | Primary predictive-maintenance path: batch trigger, event rules/IDs, openGauss event cache, read APIs, LLM explanations, work orders |
| [maintenance-analysis.md](maintenance-analysis.md) | Synchronous single-station analysis (ad-hoc/main-server path) and the shared rule/action catalogue |
| [assistant.md](assistant.md) | Chat assistant, preset workflows, SSE events and conversation storage |
| [mqtt-ghmes.md](mqtt-ghmes.md) | `ghmes/signal` mapping, 60 s device sampling vs 3 s repeated MQTT snapshots, de-duplication, status/comm semantics and watermark |

## Current operating model

```text
main server -> POST /internal/v1/maintenance/batches
            <- BatchRecord (events cached in openGauss)
frontend   -> GET /api/v1/maintenance/batches/latest
           -> GET /api/v1/maintenance/events[/{event_id}]
main server -> PUT work order copy / PUT review
```

There is no nightly timer installed in production; the main server triggers the batch.
