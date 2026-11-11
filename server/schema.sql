PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tasks (
  id          TEXT PRIMARY KEY,
  slug        TEXT NOT NULL,
  title       TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'active',
  root_path   TEXT NOT NULL,
  created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
  uid            TEXT PRIMARY KEY,
  id             TEXT NOT NULL,
  task_id        TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  kind           TEXT NOT NULL,
  prefix         TEXT NOT NULL,
  seq            INTEGER NOT NULL,
  rel_path       TEXT NOT NULL,
  sha256         TEXT NOT NULL DEFAULT '',
  w              INTEGER,
  h              INTEGER,
  bytes          INTEGER,
  mtime          REAL,
  state          TEXT NOT NULL DEFAULT 'kept',
  origin         TEXT NOT NULL,
  parent_uid     TEXT,
  label          TEXT NOT NULL DEFAULT '',
  meta           TEXT NOT NULL DEFAULT '{}',
  gate_verdict   TEXT NOT NULL DEFAULT 'pending',
  gate_tags      TEXT NOT NULL DEFAULT '[]',
  gate_threshold REAL,
  gate_release   TEXT NOT NULL DEFAULT 'none',
  gate_note      TEXT NOT NULL DEFAULT '',
  created_at     REAL NOT NULL,
  UNIQUE (task_id, id)
);
CREATE INDEX IF NOT EXISTS idx_art_task ON artifacts (task_id, created_at);

CREATE TABLE IF NOT EXISTS jobs (
  uid             TEXT PRIMARY KEY,
  id              TEXT NOT NULL,
  task_id         TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  title           TEXT NOT NULL DEFAULT '',
  spec            TEXT NOT NULL DEFAULT '{}',
  graph_rel_path  TEXT NOT NULL DEFAULT '',
  status          TEXT NOT NULL DEFAULT 'queued',
  position        REAL NOT NULL,
  depends_on      TEXT NOT NULL DEFAULT '[]',
  error           TEXT NOT NULL DEFAULT '',
  comfy_prompt_id TEXT NOT NULL DEFAULT '',
  progress        REAL NOT NULL DEFAULT 0,
  created_at      REAL NOT NULL,
  started_at      REAL,
  finished_at     REAL,
  UNIQUE (task_id, id)
);

CREATE TABLE IF NOT EXISTS requests (
  uid        TEXT PRIMARY KEY,
  task_id    TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  source     TEXT NOT NULL DEFAULT 'page',
  payload    TEXT NOT NULL DEFAULT '{}',
  status     TEXT NOT NULL DEFAULT 'pending',
  result     TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  claimed_at REAL
);

CREATE TABLE IF NOT EXISTS canvas_sessions (
  uid              TEXT PRIMARY KEY,
  id               TEXT NOT NULL,
  task_id          TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  base_uid         TEXT,
  base_sha256      TEXT NOT NULL DEFAULT '',
  canvas_w         INTEGER NOT NULL,
  canvas_h         INTEGER NOT NULL,
  data             TEXT NOT NULL DEFAULT '{}',
  png_rel_path     TEXT NOT NULL DEFAULT '',
  created_at       REAL NOT NULL,
  UNIQUE (task_id, id)
);

CREATE TABLE IF NOT EXISTS events (
  seq        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts         REAL NOT NULL,
  task_id    TEXT NOT NULL DEFAULT '',
  kind       TEXT NOT NULL,
  payload    TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_task ON events (task_id, seq);
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);