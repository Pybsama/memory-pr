-- Optional review history. Run this before opting in with mempr serve.
-- The hosted Neon API also creates the table on first use.
-- Safe to reapply. Existing rows and table definitions are left intact.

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
