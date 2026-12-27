"""The disk guard (user 2026-12-26). The server's disk, shared with Tracforce, filled up on 2026-12-15 and the crawler's
database was down 28 hours. Below LIMIT_GB free a run stops taking new work and ends cleanly (clock.time_up asks low()
once a minute), and no run starts until RESUME_GB is free. The cron's call, every minute, writes control.disk_space, so
the admin page's banner comes up within a minute, a run going or not, and goes away by itself. Frees nothing."""
import os
import shutil

LIMIT_GB = 10
RESUME_GB = 12  # more than the limit: a run started at 10.1 GB would stop again in minutes

_SAVE = ("INSERT INTO control.disk_space (id, free_gb, limit_gb, resume_gb, low, low_since, checked_at) VALUES (1, %s, %s, "
         "%s, %s, CASE WHEN %s THEN now() AT TIME ZONE 'UTC' END, now() AT TIME ZONE 'UTC') ON CONFLICT (id) DO UPDATE "
         "SET free_gb = EXCLUDED.free_gb, limit_gb = EXCLUDED.limit_gb, resume_gb = EXCLUDED.resume_gb, "
         "low = EXCLUDED.low, low_since = CASE WHEN EXCLUDED.low THEN COALESCE(disk_space.low_since, EXCLUDED.low_since) "
         "END, checked_at = EXCLUDED.checked_at")


def free_gb():
    """Free space on the disk the caches are on (on the server a Docker volume, so the server's own disk, the database's
    too), or None when it cannot be read: that never stops the crawler."""
    try:
        return shutil.disk_usage(os.environ.get("DOCS_DIR") or "/").free / 1024 ** 3
    except OSError:
        return None


def low():
    free = free_gb()
    return free is not None and free < LIMIT_GB


def check(conn):
    """True while no run may start. Writes the free space for the admin page; the caller commits."""
    free = free_gb()
    if free is None:
        return False
    is_low = free < LIMIT_GB
    try:
        with conn.transaction(), conn.cursor() as cur:  # a savepoint: before the migration has run there is no table
            cur.execute("SELECT low FROM control.disk_space WHERE id = 1")
            was = cur.fetchone()
            is_low = is_low or bool(was and was[0] and free < RESUME_GB)
            cur.execute(_SAVE, (round(free, 1), LIMIT_GB, RESUME_GB, is_low, is_low))
    except Exception:
        pass  # the banner is lost, the guard is not
    return is_low
