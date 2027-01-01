-- طابور طلبات تعريب عرّبها: بيانات وصفية وحالات فقط.
-- النصوص الأصلية في R2 الخاص، لا هنا ولا في أي مستودع.
CREATE TABLE IF NOT EXISTS submissions (
  id TEXT PRIMARY KEY,
  payload_sha256 TEXT NOT NULL UNIQUE,
  game_name TEXT NOT NULL,
  engine TEXT NOT NULL,
  mode TEXT NOT NULL,
  text_count INTEGER NOT NULL DEFAULT 0,
  file_count INTEGER NOT NULL DEFAULT 0,
  total_bytes INTEGER NOT NULL DEFAULT 0,
  compressed_bytes INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'quarantined'
    CHECK (status IN ('received','quarantined','validated','queued','translating','testing','published','rejected','needs-info')),
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_submissions_status_created
  ON submissions(status, created_at);

-- رموز إيصال مهشّمة؛ الرمز الخام عند اللاعب فقط، ورفع مكرر يضيف إيصالًا جديدًا
CREATE TABLE IF NOT EXISTS receipts (
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  receipt_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (submission_id, receipt_hash)
);

CREATE TABLE IF NOT EXISTS submission_files (
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  path TEXT NOT NULL,
  size INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  r2_key TEXT NOT NULL,
  PRIMARY KEY (submission_id, path)
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  submission_id TEXT NOT NULL,
  action TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

-- حد معدل أساسي بمفتاح مهشّم، بلا حفظ IP خام
CREATE TABLE IF NOT EXISTS rate_limits (
  key TEXT NOT NULL,
  window_start INTEGER NOT NULL,
  count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (key, window_start)
);
