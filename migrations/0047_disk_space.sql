-- The server's free disk space as the crawler last saw it (crawler/disk.py, user 2026-12-26): one row, written by the
-- cron's call every minute. While low is true no run starts, and the admin page shows a banner. Additive: a new table
-- and its grants.
CREATE TABLE IF NOT EXISTS control.disk_space (
  id integer PRIMARY KEY CHECK (id = 1),
  free_gb numeric(8,1) NOT NULL,
  limit_gb numeric(8,1) NOT NULL,
  resume_gb numeric(8,1) NOT NULL,
  low boolean NOT NULL,
  low_since timestamp without time zone NULL,
  checked_at timestamp without time zone NOT NULL
);

GRANT SELECT, INSERT, UPDATE ON control.disk_space TO eq_runtime;
GRANT SELECT ON control.disk_space TO eq_admin;
