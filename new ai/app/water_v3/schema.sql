CREATE TABLE IF NOT EXISTS observations (
    seq INTEGER PRIMARY KEY,
    lane TEXT NOT NULL CHECK(lane IN ('live','replay')),
    pond TEXT NOT NULL,
    source_id TEXT NOT NULL,
    observed TEXT NOT NULL,
    received TEXT NOT NULL,
    reading TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','done','late','error')),
    attempts INTEGER NOT NULL DEFAULT 0,
    UNIQUE(lane,pond,source_id), UNIQUE(lane,pond,observed)
);
CREATE INDEX IF NOT EXISTS obs_pending ON observations(state,seq);
CREATE INDEX IF NOT EXISTS obs_window ON observations(lane,pond,observed,received);
CREATE TABLE IF NOT EXISTS predictions (
    seq INTEGER PRIMARY KEY REFERENCES observations(seq),
    version TEXT NOT NULL,
    artifact_sha TEXT NOT NULL,
    issued TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    payload TEXT NOT NULL,
    snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS prediction_targets (
    seq INTEGER NOT NULL REFERENCES predictions(seq),
    domain TEXT NOT NULL CHECK(domain IN ('forecast','risk')),
    parameter TEXT NOT NULL,
    horizon INTEGER NOT NULL CHECK(horizon IN (30,60,120)),
    target_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    value REAL NOT NULL,
    baseline REAL,
    lower_interval REAL,
    upper_interval REAL,
    alert INTEGER,
    score_threshold REAL,
    PRIMARY KEY (seq,domain,parameter,horizon)
);
CREATE INDEX IF NOT EXISTS pending_evaluation ON prediction_targets(due_at,seq);
CREATE TABLE IF NOT EXISTS evaluations (
    seq INTEGER NOT NULL,
    domain TEXT NOT NULL,
    parameter TEXT NOT NULL,
    horizon INTEGER NOT NULL,
    evaluated_at TEXT NOT NULL,
    actual_at TEXT,
    actual REAL,
    status TEXT NOT NULL,
    absolute_error REAL,
    squared_error REAL,
    baseline_error REAL,
    covered INTEGER,
    bias REAL,
    PRIMARY KEY(seq,domain,parameter,horizon),
    FOREIGN KEY(seq,domain,parameter,horizon) REFERENCES prediction_targets(seq,domain,parameter,horizon)
);
CREATE TABLE IF NOT EXISTS anomaly_events (
    event_id TEXT PRIMARY KEY,
    lane TEXT NOT NULL,
    pond TEXT NOT NULL,
    parameter TEXT NOT NULL,
    reason TEXT NOT NULL,
    started TEXT NOT NULL,
    latest_detection TEXT NOT NULL,
    ended TEXT,
    status TEXT NOT NULL,
    confirmed_at TEXT,
    notified_at TEXT,
    severity TEXT NOT NULL,
    version TEXT NOT NULL,
    score REAL,
    streak INTEGER NOT NULL,
    clears INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS event_pond ON anomaly_events(lane,pond,started);
CREATE UNIQUE INDEX IF NOT EXISTS active_event ON anomaly_events(lane,pond,parameter,reason) WHERE ended IS NULL;
CREATE TABLE IF NOT EXISTS anomaly_reviews (
    id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES anomaly_events(event_id),
    reviewed_at TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('confirmed','dismissed','inconclusive')),
    note TEXT
);
CREATE TABLE IF NOT EXISTS model_registry (
    digest TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    artifact_location TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    manifest TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('champion','challenger','retired'))
);
CREATE UNIQUE INDEX IF NOT EXISTS single_champion ON model_registry(role) WHERE role='champion';
CREATE TABLE IF NOT EXISTS model_actions (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    action TEXT NOT NULL,
    digest TEXT NOT NULL REFERENCES model_registry(digest),
    reviewer TEXT NOT NULL,
    evidence TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_cursor (
    source TEXT PRIMARY KEY,
    cursor TEXT NOT NULL
);
