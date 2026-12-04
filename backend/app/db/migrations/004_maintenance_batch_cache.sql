-- Precomputed daily predictive-maintenance batches and their events.
-- The main server remains authoritative for work orders; these tables are a read model
-- used by the frontend/assistant and by the batch trigger. JSON is stored as TEXT for
-- openGauss compatibility.

CREATE TABLE maintenance_batch (
    batch_id        VARCHAR(128) PRIMARY KEY,
    window_start    TIMESTAMP WITH TIME ZONE NOT NULL,
    window_end      TIMESTAMP WITH TIME ZONE NOT NULL,
    data_cutoff     TIMESTAMP WITH TIME ZONE,
    mqtt_watermark  VARCHAR(64),
    status          VARCHAR(16) NOT NULL
                    CHECK (status IN ('running', 'ready', 'partial', 'failed')),
    versions        TEXT,          -- JSON: rule/action/prompt/model versions
    error           TEXT,
    created_at      TIMESTAMP WITH TIME ZONE NOT NULL,
    completed_at    TIMESTAMP WITH TIME ZONE
);
CREATE INDEX ix_mb_window ON maintenance_batch (window_start, window_end, status);
CREATE INDEX ix_mb_created ON maintenance_batch (created_at);

CREATE TABLE maintenance_event_cache (
    batch_id         VARCHAR(128) NOT NULL
                     REFERENCES maintenance_batch (batch_id) ON DELETE CASCADE,
    event_id         VARCHAR(64)  NOT NULL,
    site_id          VARCHAR(64)  NOT NULL,
    equipment_id     VARCHAR(64)  NOT NULL,
    risk_type        VARCHAR(20)  NOT NULL
                     CHECK (risk_type IN ('detector', 'backup_power', 'general')),
    health_level     VARCHAR(20)  NOT NULL
                     CHECK (health_level IN ('watch', 'inspect', 'insufficient_data')),
    start_time       TIMESTAMP WITH TIME ZONE NOT NULL,
    end_time         TIMESTAMP WITH TIME ZONE NOT NULL,
    open_at_start    BOOLEAN      NOT NULL DEFAULT FALSE,
    open_at_end      BOOLEAN      NOT NULL DEFAULT FALSE,
    result_json      TEXT         NOT NULL,   -- JSON: summary/findings/actions/evidence
    comparisons_json TEXT,                     -- JSON: last month / last year
    updated_at       TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (batch_id, event_id)
);
CREATE INDEX ix_mec_site ON maintenance_event_cache (site_id, start_time);
CREATE INDEX ix_mec_event ON maintenance_event_cache (event_id);
