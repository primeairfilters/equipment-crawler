"""The all stop (user 2026-12-26: "create an all stop for the crawler so I can set it so it doesn't run at all"). With "Run
all the time" off the nightly times still start a run, so nothing turned the crawler off for good."""
from datetime import datetime

import pytest

from support import connect
from test_nightly_window import admin_conn, started_a_run  # noqa: F401
from test_p11_cli import cli

IN_THE_WINDOW = datetime(2030, 7, 1, 9, 30)  # 2:30 AM Pacific


@pytest.fixture
def owner():
    """The migrate user may change settings (the crawler's own may not); rolled back, so the switch never stays on."""
    conn = connect("migrate", autocommit=False)
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def all_stop(conn, on=True):
    with conn.cursor() as cur:
        cur.execute("UPDATE control.settings SET all_stop = %s, window_start_hour = 2, window_start_minute = 0, "
                    "window_stop_hour = 6, window_stop_minute = 0, run_nonstop = false WHERE id = 1", (on,))


def test_it_is_off_by_default_and_the_admin_page_can_turn_it_on(runtime_conn, admin_conn):
    from crawler.clock import stopped
    assert stopped(runtime_conn) is False
    all_stop(admin_conn)
    assert stopped(admin_conn) is True


def test_nothing_starts_on_its_times_or_all_the_time(owner, monkeypatch):
    import crawler.clock
    assert started_a_run(owner, monkeypatch, IN_THE_WINDOW)  # it would have
    all_stop(owner)
    assert not started_a_run(owner, monkeypatch, IN_THE_WINDOW)
    monkeypatch.setattr(crawler.clock, "nonstop", lambda conn: True)
    assert not started_a_run(owner, monkeypatch, IN_THE_WINDOW)
    all_stop(owner, on=False)
    assert started_a_run(owner, monkeypatch, IN_THE_WINDOW)


def test_a_run_that_is_going_stops(owner, monkeypatch):
    import crawler.clock
    from crawler.clock import current_stop
    monkeypatch.setattr(crawler.clock, "nonstop", lambda conn: True)
    assert current_stop(owner, IN_THE_WINDOW) is None
    all_stop(owner)
    assert current_stop(owner, IN_THE_WINDOW) == IN_THE_WINDOW


@pytest.mark.parametrize("command", [("auto",), ("run",), ("gapfill",), ("energystar",)])
def test_a_command_by_hand_says_so_and_does_nothing(owner, monkeypatch, command):
    import crawler.auto
    import crawler.crawl
    def no(*args, **kwargs):
        raise AssertionError("it ran")
    monkeypatch.setattr(crawler.auto, "run_auto", no)
    monkeypatch.setattr(crawler.crawl, "run", no)
    all_stop(owner)
    code, out, err = cli(owner, *command)
    assert code == 0 and "All stop" in out
