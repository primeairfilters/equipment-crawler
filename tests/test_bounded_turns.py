"""Every turn has an end (user 2026-11-16): prod run 36 sat for 6.5 hours on Grundfos at 0% CPU with nothing fetched
and no query going, so the whole run, and the next one, waited for a worker that never came back. Now the AI client has
a short timeout, a brand's turn has a time limit its loops see through time_up(), and a run stops waiting for a worker
stuck past that limit and finishes without it. The workers share the test's rolled-back connection; nothing is
committed, and nothing reaches the network."""
import threading
import time
from datetime import timedelta

from p11support import world  # noqa: F401  (a fixture)
from test_crawl_workers import more_brands, run


def test_the_ai_client_gives_up_on_a_stalled_call_instead_of_waiting_half_an_hour(monkeypatch):
    import anthropic
    from crawler.ai import AnthropicClient
    made = {}
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: made.update(kwargs))
    AnthropicClient(api_key="test")
    assert made["timeout"] <= 300 and made["max_retries"] <= 1


def test_a_turn_limit_is_up_only_for_the_worker_whose_turn_it_is():
    from crawler import clock
    seen = {}
    clock.start_turn(timedelta(seconds=-1))  # already over
    try:
        other = threading.Thread(target=lambda: seen.update(other=clock.time_up()))
        other.start()
        other.join()
        assert clock.time_up() is True
        assert seen["other"] is False  # another worker's turn is not cut short
    finally:
        clock.end_turn()
    assert clock.time_up() is False  # and once the turn is over, no limit is left behind


def test_a_long_turn_stops_at_its_limit_and_the_other_brands_still_get_their_turns(world, monkeypatch):
    from crawler import auto, clock
    names = more_brands(world, 5)
    monkeypatch.setattr(auto, "TURN_LIMIT", timedelta(seconds=1))
    crawled = []

    def crawl(conn, fetcher, name, max_pages, link_checker, commit, run_id=None):
        crawled.append(name)
        if name == names[0]:  # a brand that would crawl forever without a limit
            until = time.monotonic() + 30
            while not clock.time_up() and time.monotonic() < until:
                time.sleep(0.02)
            assert clock.time_up(), "the turn limit never came"
        return {}

    monkeypatch.setattr(auto, "_crawl", crawl)
    started = time.monotonic()
    summary = run(world)
    assert time.monotonic() - started < 25
    assert summary["state"] == "done"
    assert sorted(n for n in crawled if n in names) == sorted(names)  # the limit did not end the run for the others
    assert not summary.get("waiting_for_tomorrow")


def test_a_worker_stuck_past_its_limit_is_left_behind_and_the_run_finishes(world, monkeypatch):
    from crawler import auto
    names = more_brands(world, 5)
    monkeypatch.setattr(auto, "TURN_LIMIT", timedelta(seconds=1))
    monkeypatch.setattr(auto, "STUCK_GRACE", timedelta(seconds=1))
    release = threading.Event()

    def crawl(conn, fetcher, name, max_pages, link_checker, commit, run_id=None):
        if name == names[0]:
            release.wait(60)  # blocked the way prod's was: no time_up() check, no timeout
        return {}

    monkeypatch.setattr(auto, "_crawl", crawl)
    started = time.monotonic()
    try:
        summary = run(world)
        assert time.monotonic() - started < 30, "the run waited for the stuck worker"
        assert summary["state"] == "done"
        assert any(names[0] in line and "stuck" in line for line in summary["needs_you"]), summary["needs_you"]
    finally:
        release.set()
        for t in threading.enumerate():
            if t.name.startswith("crawl-"):
                t.join(30)


def test_the_crawler_prints_every_threads_stack_when_asked():
    """`docker kill -s USR1 <container>` shows where a stuck run is, in ~/crawler-auto.log."""
    import faulthandler
    import signal
    from crawler.__main__ import main
    try:
        main(["--help"])
    except SystemExit:
        pass
    # faulthandler.register returns nothing; re-registering tells us it is set by unregister's answer
    assert faulthandler.unregister(signal.SIGUSR1) is True


# ---------------------------------------------------------------- the section step has its own time (2026-12-26)

def test_a_brand_whose_crawl_uses_its_whole_turn_still_gets_time_for_its_sections(world, monkeypatch):
    # prod: Legrand, Mammoth, Speck Pumps, York, Nortek, IKEA, Hayward and Turbo Air crawled the full 3 hours in nearly
    # every run since run 78, so the section step found its time up before its first document: 4,141 waited
    import crawler.kb
    from crawler import auto, clock
    names = more_brands(world, 1)
    monkeypatch.setattr(auto, "TURN_LIMIT", timedelta(seconds=0))
    seen = {}
    monkeypatch.setattr(auto, "_crawl", lambda *a, **k: seen.update(crawl=clock.time_up()) or {})
    monkeypatch.setattr(auto, "_coverage", lambda *a, **k: seen.update(coverage=clock.time_up()))
    monkeypatch.setattr(crawler.kb, "build_and_publish",
                        lambda conn, brand_id=None, **k: seen.setdefault("sections", clock.time_up()) and None or {})
    run(world)
    assert names and seen == {"crawl": True, "sections": False, "coverage": True}  # paid searches keep the turn's limit


def test_a_brands_sections_and_the_closing_pass_stop_at_their_own_limits(world, monkeypatch):
    # 42,499 documents wait on prod, built one brand at a time: without a limit one brand (4,429 of them) holds the other
    # workers, and the closing pass would build all that is left while nothing is crawled
    import crawler.kb
    from crawler import auto, clock
    monkeypatch.setattr(auto, "SECTIONS_LIMIT", timedelta(seconds=0.2))
    monkeypatch.setattr(auto, "CLOSING_SECTIONS_LIMIT", timedelta(seconds=0.4))
    monkeypatch.setattr(auto, "_crawl", lambda *a, **k: {})
    took = {}

    def build(conn, brand_id=None, **kwargs):
        began = time.monotonic()
        while not clock.time_up() and time.monotonic() - began < 5:
            time.sleep(0.01)
        took["closing" if brand_id is None else "brand"] = time.monotonic() - began
        return {}
    monkeypatch.setattr(crawler.kb, "build_and_publish", build)
    run(world)
    assert took["brand"] < 1 and took["closing"] < 1
    assert clock.time_up() is False  # nothing left behind for the steps after


def test_workers_waiting_their_turn_to_build_are_not_taken_for_stuck():
    from crawler import auto
    assert auto.STUCK_GRACE >= auto.SECTIONS_LIMIT * (auto.CRAWL_WORKERS + 1)


def test_documents_with_no_sections_are_built_before_rebuilds(runtime_conn, monkeypatch):
    # Breeze can find nothing in a document never built; one waiting for a rebuild still has its old sections live
    import crawler.kb
    from p3support import new_brand, q
    from test_p12_build import document
    _, brand_id = new_brand(runtime_conn)
    older, _, _ = document(runtime_conn)
    never, _, _ = document(runtime_conn)
    q(runtime_conn, "UPDATE documents SET state = 'live' WHERE id = %s RETURNING 1", (older,))
    order = []
    monkeypatch.setattr(crawler.kb, "read_original", lambda *a: crawler.kb.NO_ORIGINAL)
    monkeypatch.setattr(crawler.kb, "_build_one", lambda conn, document_id, original, summary: order.append(document_id))
    crawler.kb.build_and_publish(runtime_conn)
    assert [d for d in order if d in (older, never)] == [never, older]
