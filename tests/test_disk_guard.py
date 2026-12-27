"""The disk guard (user 2026-12-26): on 2026-12-15 the server's disk filled up, the crawler's database crashed and was
down 28 hours. Below LIMIT_GB free a run stops taking new work and ends cleanly, no run starts until RESUME_GB is free,
and control.disk_space tells the admin page, which shows a banner. Fake disk sizes; rolled back after each test."""
import types

import pytest

from p11support import serve, serve_pdf, start, world  # noqa: F401  (world is a fixture)
from p3support import q
from test_nightly_window import run


@pytest.fixture(autouse=True)
def _nothing_left_behind():
    from crawler import clock
    yield
    clock.clear()


def free(monkeypatch, gb):
    from crawler import disk
    monkeypatch.setattr(disk.shutil, "disk_usage", lambda path: types.SimpleNamespace(free=int(gb * 1024 ** 3)))


def row(conn):
    return list(q(conn, "SELECT low, free_gb::float, resume_gb::float, low_since IS NOT NULL FROM control.disk_space WHERE id = 1"))


def test_low_disk_is_recorded_and_clears_only_once_there_is_room_again(runtime_conn, monkeypatch):
    from crawler import disk
    free(monkeypatch, 9.5)
    assert disk.check(runtime_conn) is True
    assert row(runtime_conn) == [(True, 9.5, 12.0, True)]
    free(monkeypatch, 10.5)  # a little freed: starting now would stop again in minutes
    assert disk.check(runtime_conn) is True
    free(monkeypatch, 12.5)
    assert disk.check(runtime_conn) is False
    assert row(runtime_conn) == [(False, 12.5, 12.0, False)]
    free(monkeypatch, 10.5)  # not low until it is below the limit
    assert disk.check(runtime_conn) is False


def test_a_disk_that_cannot_be_read_or_recorded_never_stops_the_crawler(runtime_conn, monkeypatch):
    from crawler import disk

    def broken(path):
        raise OSError("gone")
    monkeypatch.setattr(disk.shutil, "disk_usage", broken)
    assert disk.check(runtime_conn) is False and disk.low() is False
    free(monkeypatch, 5)
    monkeypatch.setattr(disk, "_SAVE", "INSERT INTO control.no_such_table VALUES (%s, %s, %s, %s, %s, %s)")
    assert disk.check(runtime_conn) is True  # before the migration has run: still guarded
    assert q(runtime_conn, "SELECT 1")[0][0] == 1  # and the connection still works


def test_a_run_ends_cleanly_when_the_disk_gets_low_and_says_so(world, monkeypatch):
    from crawler import auto, clock
    monkeypatch.setattr(clock, "RECHECK_EVERY", clock.timedelta(0))
    serve(world, "/start", "/manual.pdf")
    serve_pdf(world, "/manual.pdf")
    start(world)
    free(monkeypatch, 50)
    from crawler import disk

    def crawl(conn, fetcher, name, *args, **kwargs):
        assert clock.time_up() is False
        free(monkeypatch, 9)
        assert clock.time_up() is True  # every loop in the run asks this
        free(monkeypatch, 11)
        assert clock.time_up() is True  # and the run does not pick up again
        return {}
    monkeypatch.setattr(auto, "_crawl", crawl)
    summary = run(world, disk_low=disk.low)
    assert summary["state"] == "done"
    assert any("disk" in line and "10 GB" in line for line in summary["needs_you"]), summary["needs_you"]
    assert "disk" in q(world.conn, "SELECT report FROM runs WHERE id = %s", (summary["run_id"],))[0][0]
    assert clock.time_up() is False  # nothing left behind


def test_no_run_starts_while_the_disk_is_low(runtime_conn, monkeypatch):
    import crawler.auto
    from test_p11_cli import cli
    free(monkeypatch, 9)
    monkeypatch.setattr(crawler.auto, "run_auto", lambda *a, **k: pytest.fail("a run started"))
    code, out, err = cli(runtime_conn, "auto")
    assert code == 0 and "disk" in out, err
    code, out, err = cli(runtime_conn, "auto", "--nightly")
    assert (code, out) == (0, ""), err  # every minute: nothing to say in the cron's log
    assert row(runtime_conn)[0][0] is True  # and the banner is up
