"""How long each step of a run and of a brand's turn takes, kept in runs.summary (2026-12-26, sweep findings F10, F12).
brand_turns timed only the crawl, so nobody could say which step took the 40 minutes after the last brand.

Fake web server, fake AI, `_testing`, one rolled-back transaction per test."""
from pathlib import Path

from p11support import crawl, serve, start, world  # noqa: F401  (world is a fixture)
from p3support import q
from test_auto_run import a_brand_with_a_manual, auto


def test_a_run_keeps_the_seconds_of_every_step_for_the_run_and_for_each_brand(world, monkeypatch):
    import crawler.auto
    monkeypatch.setattr(crawler.auto, "STEP_MIN_SECONDS", 0)
    a_brand_with_a_manual(world)
    run_id = auto(world)["run_id"]
    summary = q(world.conn, "SELECT summary FROM runs WHERE id = %s", (run_id,))[0][0]
    assert {"uploads", "sections", "word rarity", "embedding", "parse issues", "check"} <= set(summary["seconds"])
    mine = summary["brands"][world.brand]["seconds"]
    assert {"judging hosts", "crawling", "tagging", "sections", "host trials", "coverage", "waiting to tag",
            "waiting to build"} <= set(mine)
    assert {"crawl: waiting for sites", "crawl: requests", "crawl: reading"} <= set(mine)
    assert not [k for k in list(mine) + list(summary["seconds"]) if world.brand in k]  # one name per step, to add up
    assert summary["seconds_all_brands"]["crawling"] >= mine["crawling"]


def test_a_failed_step_is_timed_too_and_short_steps_of_a_brand_are_left_out(world, monkeypatch):
    # 400 brands a run: a brand's steps under a second would only fill the summary the admin page loads
    import crawler.auto
    import crawler.kb

    def fails(*a, **k):
        import time
        time.sleep(1.1)
        raise KeyError("text")
    a_brand_with_a_manual(world)
    monkeypatch.setattr(crawler.kb, "build_and_publish", fails)
    summary = auto(world)
    # (the crawl's waits are the fake clock's: 10 s between two pages)
    assert set(summary["brands"][world.brand]["seconds"]) == {"sections", "crawl: waiting for sites"}
    assert summary["brands"][world.brand]["seconds"]["sections"] >= 1


def test_the_report_names_the_longest_steps(world):
    a_brand_with_a_manual(world)
    summary = auto(world)
    summary["seconds"], summary["seconds_all_brands"] = {"check": 300, "prune": 2}, {"crawling": 7200, "sections": 1800}
    from datetime import datetime

    from crawler.auto import _report
    text = _report(summary, datetime(2026, 12, 26))
    assert "Time in brands' turns: crawling 2.0 h, sections 30 min" in text
    assert "Time in the run's own steps: check 5 min, prune 2 s" in text


def test_a_crawl_says_where_its_time_went(world):
    serve(world, "/start", "/a")
    serve(world, "/a")
    start(world)
    seconds = crawl(world)["seconds"]
    assert set(seconds) == {"waiting for sites", "requests", "reading", "link check"}
    assert seconds["waiting for sites"] >= 10  # the polite gap between the two pages, by the fake clock's sleeps


def test_a_run_prints_as_it_goes():
    text = (Path(__file__).resolve().parent.parent / "Dockerfile").read_text()
    assert "PYTHONUNBUFFERED=1" in text
