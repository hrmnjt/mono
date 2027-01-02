CREATE TABLE IF NOT EXISTS sync_batches (
  seq        INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id   TEXT NOT NULL UNIQUE,
  v          INTEGER NOT NULL,
  kv         INTEGER NOT NULL,
  blob       TEXT NOT NULL,
  created_at TEXT NOT NULL
);
