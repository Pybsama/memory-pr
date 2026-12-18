-- Optional review audit log for the hosted memory-pr backend (Neon Postgres).
-- The backend creates this table itself on first use (CREATE TABLE IF NOT EXISTS),
-- so running this file by hand is optional. Safe to run more than once.

CREATE TABLE IF NOT EXISTS review_logs (
  id BIGSERIAL PRIMARY KEY,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  endpoint TEXT NOT NULL,            -- /api/review, /api/learn or /api/pull-requests
  event_type TEXT NOT NULL,          -- review, scan or playground_pr
  verdict TEXT NOT NULL CHECK (verdict IN ('passed', 'blocked')),
  blocked BOOLEAN NOT NULL,
  blocked_count INTEGER NOT NULL DEFAULT 0,
  warning_count INTEGER NOT NULL DEFAULT 0,
  rules TEXT[] NOT NULL DEFAULT '{}', -- ids of the blocking rules that fired
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS review_logs_created_at_idx ON review_logs (created_at DESC);
