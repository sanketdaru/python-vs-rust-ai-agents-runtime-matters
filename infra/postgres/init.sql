CREATE TABLE IF NOT EXISTS runs (
    run_id       UUID PRIMARY KEY,
    runtime      TEXT NOT NULL CHECK (runtime IN ('python','rust')),
    mode         TEXT NOT NULL CHECK (mode IN ('isolated','realistic')),
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    total_ms     NUMERIC,
    status       TEXT NOT NULL DEFAULT 'running'
);

CREATE TABLE IF NOT EXISTS steps (
    id          BIGSERIAL PRIMARY KEY,
    run_id      UUID NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    seq         INT NOT NULL,
    step        TEXT NOT NULL,
    duration_ms NUMERIC NOT NULL
);

CREATE TABLE IF NOT EXISTS results (
    run_id       UUID PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
    payload      JSONB NOT NULL,
    artifact_key TEXT
);

CREATE TABLE IF NOT EXISTS corpus_manifest (
    doc_key   TEXT PRIMARY KEY,
    sha256    TEXT NOT NULL,
    n_bytes   INT NOT NULL
);
