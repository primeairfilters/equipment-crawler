"""P17 (D73; Q19, Q20): `./crawl auto`, the nightly run (2 AM, launchd on the Mac for now).

One pass for every active brand, highest admin-page priority first, with nobody at the keyboard:
0. The admin page's brands (control.brands) are read: new ones linked, pauses, budgets and switches copied (P19). A
   brand never discovered and with no start address (one typed on the page) is asked about once and its own site
   approved (crawler/control.py). Documents uploaded on the page are taken in (crawler/uploads.py, D84).
1. Crawl: sitemaps, then the brand's work list from `pages`: new PDFs, new pages, then rechecks and failed pages whose
   wait is over, until the turn ends (CRAWLER_WORK_LIST.md).
2. AI tagging: submit, then poll every poll_seconds until the brand's answers are collected or wait_seconds pass
   (what is still out is collected by the next run).
2b. Coverage (P20, crawler/coverage.py): the public model list once a month, gap-fill web searches and the site's
   own search for families with no manual (found manuals are crawled the next night), coverage and phase.
3. Sections, embeddings, prune (as the migrate role), Breeze misses sorted (P21, crawler/misses.py), parse issues (crawler/issues.py: retried after a code change
   before the crawl, scanned and written as a Markdown fix list after the build), check.
4. A report: a crawl.runs row (the admin page reads it) and DOCS_DIR/.runs/run-<id>.txt.

One run at a time: a PostgreSQL advisory lock held for the run (it goes with the session, so a crashed run never
blocks the next); a row a crashed run left 'running' is marked 'interrupted'. Every step can be stopped and started
again (pages due, batches out, sections and vectors missing are all read back from the database), so the next run
finishes what an interrupted one left.

Paid steps (the AI link check and tagging) stop for a brand that has spent its monthly budget (brands.monthly_budget_usd,
$5 by default, Q25); the monthly cap (AI_MONTHLY_CAP_USD) holds for everything but section embedding, which has its
own $5 a month (embed.EMBED_MONTHLY_USD). Free steps always run. A
stopped brand (`./crawl stop`, the admin page's pause) is skipped. One step failing is reported and the run goes on.
"""
import json
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal

LOCK_KEY = 7_316_002_017  # pg advisory lock: one `auto` run at a time
AUTO_MAX_PAGES = None  # no page cap: a brand's turn ends at TURN_LIMIT or when its list is empty (CRAWLER_WORK_LIST.md D4)
WAIT_SECONDS = 2 * 3600  # how long a run waits for the AI's tagging answers
POLL_SECONDS = 300
CRAWL_WORKERS = 5  # brands crawled at once (user 2026-11-06); each site still gets one request at a time (fetch.py)
# Every turn has an end (user 2026-11-16, prod run 36 sat 6.5 hours on Grundfos): a brand's loops stop at TURN_LIMIT
# (the rest is picked up next run), and a worker still not back STUCK_GRACE after that is left behind.
TURN_LIMIT = timedelta(hours=3)
STUCK_GRACE = timedelta(minutes=30)  # past the turn; its sections (SECTIONS_LIMIT) are inside it
# A turn's sections have their own time: on the turn's, a brand whose crawl took all of it built none (prod 2026-12-26:
# 8 brands, 4,141 documents), and one with thousands waiting would keep the other brands' sections waiting. The
# closing pass takes what is left, for a while: nothing is crawled meanwhile. The rest waits for the next run.
SECTIONS_LIMIT = timedelta(minutes=15)
CLOSING_SECTIONS_LIMIT = timedelta(hours=1)
COMPRESS_SECONDS = 600  # a run's share of gzipping the layouts kept before 2026-12-27 (keptfiles.py), until none is left
STEP_MIN_SECONDS = 1  # a brand's shorter steps are not kept: 400 brands a run, and the admin page loads the summary


def _rows(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall() if cur.description else []


@contextmanager
def _timed(seconds, kind):
    """Adds how long the block took to seconds[kind], also when it fails."""
    began = time.monotonic()
    try:
        yield
    finally:
        seconds[kind] = seconds.get(kind, 0) + time.monotonic() - began


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def run_going(conn):
    """True while another `auto` holds the lock (asked without leaving a skipped row behind)."""
    if not _rows(conn, "SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,))[0][0]:
        return True
    _rows(conn, "SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
    return False


def run_auto(conn, *, fetcher, link_checker=None, ai_client=None, embedder=None, owner_connect=None, commit=None,
             sleep=time.sleep, now=None, max_pages=AUTO_MAX_PAGES, wait_seconds=WAIT_SECONDS,
             poll_seconds=POLL_SECONDS, public_lists=True, stop_at=None, clock=None, recheck=None, workers=1, connect=None,
             make_fetcher=None, disk_low=None):
    """disk_low() true ends the run cleanly (crawler/disk.py). Returns the run's summary: state ('done' or 'skipped'), run_id, brands {name: {...}}, documents_added,
    documents_retired, embedded, ai_spent, needs_you [lines], interrupted_runs."""
    commit = commit or (lambda: None)
    if not _rows(conn, "SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,))[0][0]:
        run_id = _rows(conn, "INSERT INTO runs (state, finished_at, summary) VALUES ('skipped', now() AT TIME ZONE "
                             "'UTC', %s) RETURNING id", (json.dumps({"why": "another run is still going"}),))[0][0]
        commit()
        return {"state": "skipped", "run_id": run_id, "brands": {}, "needs_you": []}
    from crawler import clock as window
    timed = stop_at is not None or recheck is not None
    if timed:  # P24: the nightly window (stop_at is 6 AM Pacific, in UTC); a run by hand has none
        window.set_stop(stop_at, clock, recheck)
    window.watch_disk(disk_low)
    try:
        # now: a datetime fixes the clock for the whole run (tests), a function is the clock; by default the real one.
        # Steps that count this month's money read it at the time (2026-11-29: a run going at midnight on the 1st kept
        # the month it started in, so it made no missing-manual searches until it ended).
        current = now if callable(now) else (lambda: now) if now else _utcnow
        return _run(conn, fetcher, link_checker, ai_client, embedder, owner_connect, commit, sleep,
                    current(), max_pages, wait_seconds, poll_seconds, public_lists, workers, connect, make_fetcher,
                    current)
    finally:
        if timed:
            window.clear()
        window.watch_disk(None)
        _rows(conn, "SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))


def _run(conn, fetcher, link_checker, ai_client, embedder, owner_connect, commit, sleep, now, max_pages, wait_seconds,
         poll_seconds, public_lists, workers=1, connect=None, make_fetcher=None, current=None):
    """now: when the run started (its report, what is new since); current(): the time now, for this month's money."""
    current = current or (lambda: now)
    interrupted = len(_rows(conn, "UPDATE runs SET state = 'interrupted', finished_at = now() AT TIME ZONE 'UTC' "
                                  "WHERE state = 'running' RETURNING id"))
    run_id = _rows(conn, "INSERT INTO runs (state) VALUES ('running') RETURNING id")[0][0]
    first_document = _rows(conn, "SELECT COALESCE(MAX(id), 0) FROM documents")[0][0]
    retired_before = _rows(conn, "SELECT COUNT(*) FROM documents WHERE state = 'retired'")[0][0]
    first_call = _rows(conn, "SELECT COALESCE(MAX(id), 0) FROM ai_calls")[0][0]
    commit()
    from crawler import clock as window
    summary = {"stop_at": window._stop_at, "state": "done", "run_id": run_id, "brands": {}, "needs_you": [],
               "interrupted_runs": interrupted,
               "embedded": 0, "pruned": None, "hosts": [],
               "seconds": {}, "seconds_all_brands": {}}  # step -> seconds: the run's own steps; every brand's, added up

    def stepper(conn, commit, seconds):
        """step(name, work, kind): kind is the step's name in the times, the same for every brand."""
        def step(name, work, kind=None):
            try:
                with _timed(seconds, kind or name):
                    return work()
            except Exception as exc:  # one step failing is reported; the rest of the run goes on
                conn.rollback()
                summary["needs_you"].append(f"{name} failed: {exc.__class__.__name__}: {str(exc)[:200]}")
                return None
            finally:
                commit()
        return step

    step = stepper(conn, commit, summary["seconds"])

    def month_start():
        return current().replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    step("reading the admin page's brands", lambda: _sync(conn))
    from crawler.kb import follow_trades
    summary["trades"] = step("following the brands' trades", lambda: follow_trades(conn)) or {}
    summary["sections_built"] = 0

    def vectors(label):
        """Search vectors for live sections without them. Run first (what last night built) and last, so a window
        the brands use up never leaves built sections unsearchable (prod run 6, 2026-11-01)."""
        if embedder is None:
            return
        from crawler.embed import embed_pass
        embedded = step(label, lambda: embed_pass(conn, embedder, after_request=commit))
        summary["embedded"] += (embedded or {}).get("embedded", 0)
        if embedded and embedded.get("capped") and "embedding stopped at its own $5 a month" not in summary["needs_you"]:
            summary["needs_you"].append("embedding stopped at its own $5 a month")

    def start_of_run():
        """Beside the workers, not before them (user 2026-11-07: prod run 19's worker cards sat idle while the run
        re-read every PDF with a parse issue). Returns the parse-issue retry's counts."""
        if ai_client is not None:  # first: brands Breeze missed, then never looked up, then the 90-day redo (D14)
            summary["websites_found"] = step("finding where brands publish",
                                             lambda: _find_websites(conn, ai_client, summary, commit)) or 0
        summary["uploads"] = step("uploads", lambda: _uploads(conn, commit)) or {"added": 0, "already_had": 0,
                                                                                 "rejected": 0}
        retried = step("retrying parse issues after code changes", lambda: _retry_issues(conn, commit)) or {}
        from crawler.known_models import link_known_models, link_sister_brand_models  # free, no AI
        summary["models_linked"] = step("linking known models to manuals", lambda: link_known_models(conn)) or 0
        # a model a sister brand also sells is linked under that brand too (Rheem/Ruud, Carrier/Bryant/Payne)
        summary["sister_models_linked"] = step("linking sister-brand models", lambda: link_sister_brand_models(conn)) or 0
        from crawler.documents import reread_unread  # a few kept PDFs with no text read again (free, no AI)
        summary["reread"] = (step("reading again PDFs with no text",
                                  lambda: reread_unread(conn, after_document=commit)) or {}).get("read", 0)
        step("parse issue list", lambda: _report_if_stale(conn, commit))
        vectors("embedding what last night built")
        return retried

    from crawler.clock import time_up
    summary["waiting_for_tomorrow"] = []
    names = {}
    answered = set()  # brands whose tagging answers came back this run: their coverage is counted again at the end
    # P24: the brand whose last turn is oldest goes first (one the window did not reach yesterday), then priority
    queue = list(_rows(conn, "SELECT b.id, b.name, b.monthly_budget_usd, b.discovered_at IS NOT NULL OR EXISTS (SELECT 1 FROM "
                        "start_urls s WHERE s.brand_id = b.id) FROM brands b "
                        "LEFT JOIN control.brands c ON c.crawl_brand_id = b.id WHERE b.status = 'active' "
                        "ORDER BY COALESCE(b.last_turn_run, 0), COALESCE(c.priority, 0) DESC, b.id"))
    together = threading.Lock()  # the queue and the counts every worker adds to
    one_ai = threading.Lock()  # tagging sent and answers taken in by one worker at a time: none taken in twice
    one_build = threading.Lock()  # sections for one brand at a time: brands share manuals
    to_build = []  # brands whose sections wait for the worker that is building; no worker waits for them

    def take():
        with together:
            if queue and (summary["waiting_for_tomorrow"] or time_up()):
                summary["waiting_for_tomorrow"] += [b[1] for b in queue]  # still due: first tomorrow
                queue.clear()
            return queue.pop(0) if queue else None

    def build_sections(conn, commit, step, name, mine, showing):
        """This turn's brands (mine), then the ones other workers left meanwhile, while brands are still to be crawled.
        Another worker building already: it gets mine, and this one goes on crawling (prod run 89, 2026-12-27: four of
        five workers stood still, waiting to build). What is left at the end is the closing pass's."""
        from crawler.kb import build_and_publish
        with together:
            to_build[:] = mine + [b for b in to_build if b not in mine]
        if not one_build.acquire(blocking=False):
            return
        try:
            while True:
                with together:
                    brand_id = next((b for b in to_build if b in mine or queue), None)
                    if brand_id is None:
                        return
                    to_build.remove(brand_id)
                building = names.get(brand_id, name)
                if brand_id not in mine:
                    showing(building)  # the card, and the stuck check's clock: each brand has its own SECTIONS_LIMIT
                with window.for_at_most(SECTIONS_LIMIT):
                    done = step(f"sections for {building}",
                                lambda: build_and_publish(conn, brand_id=brand_id, after_document=commit), "sections")
                summary["sections_built"] += (done or {}).get("built", 0)
        finally:
            one_build.release()

    def turn(conn, fetcher, commit, showing, brand_id, name, budget, discovered):
        seconds = {}
        step = stepper(conn, commit, seconds)
        _rows(conn, "UPDATE brands SET last_turn_run = %s WHERE id = %s", (run_id, brand_id))
        commit()
        spent = _rows(conn, "SELECT COALESCE(SUM(cost_usd), 0) FROM ai_calls WHERE brand_id = %s AND created_at >= %s",
                      (brand_id, month_start()))[0][0]
        over = Decimal(spent) >= Decimal(budget)
        row = summary["brands"][name] = {"fetched": 0, "not_modified": 0, "failed": 0, "refused": 0, "tagged": 0,
                                         "waiting_for_ai": 0, "over_budget": over, "spent_this_month": float(spent)}
        if over:
            summary["needs_you"].append(f"{name} has spent its ${budget} AI budget this month (${spent:.2f}): crawling "
                                        "goes on, tagging waits for next month or a higher budget")
        if not discovered and not over and ai_client is not None:
            step(f"finding where {name} publishes", lambda: _discover(conn, ai_client, brand_id, name, summary),
                 "finding where it publishes")
        step(f"judging hosts for {name}", lambda: _hosts(conn, ai_client, brand_id, name, over, summary),
             "judging hosts")
        crawled = step(f"crawling {name}", lambda: _crawl(conn, fetcher, name, max_pages,
                                                          None if over else link_checker, commit, run_id),
                       "crawling")
        if crawled:
            for part, took in crawled.get("seconds", {}).items():
                seconds[f"crawl: {part}"] = took
            row.update({k: crawled.get(k, 0) for k in ("fetched", "not_modified", "failed", "refused")})
        names[brand_id] = name
        with _timed(seconds, "waiting to tag"):
            one_ai.acquire()
        try:
            if not over and ai_client is not None:  # += : another worker may have counted answers in already
                row["tagged"] += step(f"tagging {name}", lambda: _tag(conn, ai_client, name, commit), "tagging") or 0
            # answers that came back for any brand, this one's or an earlier one's, go live in this turn: no brand
            # waits for its own answers before the next is crawled (prod run 6, 2026-11-01)
            came_back = (step("collecting tagging answers", lambda: _collect_answers(conn, ai_client, commit)) or {}
                         if ai_client is not None else {})
            _count_tagged(summary, names, came_back)
            answered.update(came_back)
        finally:
            one_ai.release()
        step(f"host trials for {name}", lambda: _trials(conn, brand_id, name, summary), "host trials")
        row["coverage"] = step(f"coverage for {name}", lambda: _coverage(
            conn, fetcher if public_lists else None, None if over else ai_client, brand_id, name, first_document,
            run_id, current(), commit), "coverage")
        row["waiting_for_ai"] = _rows(conn, "SELECT COUNT(*) FROM pages WHERE brand_id = %s AND ai_batch_id IS NOT NULL",
                                      (brand_id,))[0][0]
        # last: it may take in other brands' sections, and this brand's searches above keep to the turn's own limit
        build_sections(conn, commit, step, name, [brand_id] + [b for b in came_back if b != brand_id], showing)
        # The admin page's "Download for Claude" hands over the stored fix list, so it follows the problems found
        # during the day, not just the night's scan (user 2026-11-07).
        step("parse issue list", lambda: _report_if_stale(conn, commit))
        row["seconds"] = {kind: round(took, 1) for kind, took in seconds.items() if took >= STEP_MIN_SECONDS}
        with together:
            for kind, took in seconds.items():
                summary["seconds_all_brands"][kind] = summary["seconds_all_brands"].get(kind, 0) + took

    def work(conn, fetcher, commit, showing=lambda name: None):
        while (brand := take()) is not None:
            showing(brand[1])
            window.start_turn(TURN_LIMIT)
            try:
                turn(conn, fetcher, commit, showing, *brand)
            finally:
                window.end_turn()
        showing(None)

    if workers > 1 and connect is not None:
        wait = _workers(workers, connect, make_fetcher, conn, commit, work, summary)
        try:
            retried = start_of_run()
        finally:
            wait()
    else:
        retried = start_of_run()
        work(conn, fetcher, commit)

    if ai_client is not None:  # uploads with no brand, or under a paused brand, sit where the loop above never reaches
        for brand_id, name in _rows(conn, "SELECT DISTINCT b.id, b.name FROM control.uploads u JOIN pages p ON p.id = "
                                          "u.page_id JOIN brands b ON b.id = p.brand_id WHERE b.status <> 'active' AND "
                                          "(p.extraction_status = 'waiting' OR p.ai_batch_id IS NOT NULL) ORDER BY b.id"):
            step(f"tagging uploads of {name}", lambda: _tag(conn, ai_client, name, commit), "tagging uploads")
        # the one wait of the night: for answers still out, until they are all in, the wait is over or it is 6 AM
        came_back = step("waiting for tagging answers", lambda: _wait_for_answers(
            conn, ai_client, commit, sleep, wait_seconds, poll_seconds)) or {}
        _count_tagged(summary, names, came_back)
        answered.update(came_back)
        for brand_id in came_back:
            row = summary["brands"].get(names.get(brand_id))
            if row is not None:
                row["waiting_for_ai"] = _rows(conn, "SELECT COUNT(*) FROM pages WHERE brand_id = %s AND ai_batch_id IS "
                                                    "NOT NULL", (brand_id,))[0][0]
        from crawler.coverage import recount
        for brand_id in sorted(answered):
            step(f"coverage again for {names.get(brand_id, brand_id)}", lambda: recount(conn, brand_id), "coverage again")

    from crawler.kb import build_and_publish, check
    # whatever no turn built (uploads, a re-read after a reader change); each stops at the stop time by itself
    with window.for_at_most(CLOSING_SECTIONS_LIMIT):
        built = step("sections", lambda: build_and_publish(conn, after_document=commit))
    summary["sections_built"] += (built or {}).get("built", 0)
    from crawler.kb import refresh_word_rarity
    step("word rarity", lambda: refresh_word_rarity(conn))  # after every step above that turns sections on or off
    vectors("embedding")
    if owner_connect is not None:
        summary["pruned"] = step("prune", lambda: _prune(owner_connect))
    sorted_misses = step("sorting Breeze misses", lambda: _misses(conn, ai_client, embedder, current(), commit)) or {}
    summary["misses"] = sorted_misses
    for brand, count in sorted_misses.get("uncovered", []):
        summary["needs_you"].append(f"Breeze was asked about {brand} {count} time(s), a brand the crawler does not "
                                    "have: add it on the admin page if you want it")
    step("websites that wait", lambda: _waiting_sites(conn, summary))
    if sorted_misses.get("close_brand"):
        summary["needs_you"].append(f"{sorted_misses['close_brand']} brand name(s) Breeze was asked about are close to "
                                    "brands we have: pick one on the admin page's Breeze misses tab")
    found = step("parse issues", lambda: _scan_issues(conn, now)) or {}
    summary["issues"] = {"open": found.get("open", 0), "new": found.get("new", 0),
                         "retried": retried.get("retried", 0), "fixed": retried.get("fixed", 0) + found.get("fixed", 0)}
    report = step("check", lambda: check(conn)) or {}
    for key, words in (("live_without_sections", "live manuals with no live sections"),
                       ("hidden_but_live", "hidden manuals still live"),
                       ("live_but_not_current", "manuals with an old build live"),
                       ("likely_duplicates", "likely duplicate pairs"),
                       ("missing_originals", "live manuals whose original is missing")):
        if report.get(key):
            summary["needs_you"].append(f"check: {len(report[key])} {words}: {report[key][:10]}")
    from crawler.keptfiles import compress
    until = time.monotonic() + COMPRESS_SECONDS  # also in a run the low disk is ending: it frees space
    summary["layouts_compressed"] = step("compressing saved layouts", lambda: compress(
        lambda: time.monotonic() < until and (window.disk_stopped() or not window.time_up())))
    summary["documents_added"] = _rows(conn, "SELECT COUNT(*) FROM documents WHERE id > %s", (first_document,))[0][0]
    summary["documents_retired"] = max(0, _rows(conn, "SELECT COUNT(*) FROM documents WHERE state = 'retired'")[0][0]
                                       - retired_before)
    summary["ai_spent"] = float(_rows(conn, "SELECT COALESCE(SUM(cost_usd), 0) FROM ai_calls WHERE id > %s",
                                      (first_call,))[0][0])
    summary["ai_spent_month"] = float(_rows(conn, "SELECT COALESCE(SUM(cost_usd), 0) FROM ai_calls WHERE created_at >= %s",
                                            (month_start(),))[0][0])
    for seconds in (summary["seconds"], summary["seconds_all_brands"]):
        seconds.update({kind: round(took, 1) for kind, took in seconds.items()})
    if window.disk_stopped():
        from crawler.disk import LIMIT_GB, RESUME_GB
        summary["needs_you"].insert(0, f"stopped early: the server's disk had less than {LIMIT_GB} GB free. The crawler "
                                       f"starts again by itself once {RESUME_GB} GB is free")
    text = _report(summary, now)
    _rows(conn, "UPDATE runs SET state = 'done', finished_at = now() AT TIME ZONE 'UTC', summary = %s, report = %s "
                "WHERE id = %s", (json.dumps(summary, default=str), text, run_id))
    commit()
    _write_report(run_id, text)
    return summary


GAP_SEARCHES_PER_RUN = 20  # per brand per night; gapfill's monthly cap (2,000) and the AI cap hold too


def _coverage(conn, fetcher, client, brand_id, name, first_document, run_id, now, commit):
    """P20: the brand's public model list (monthly), web searches and site searches for families with no manual,
    then its coverage and phase. Paid searches only with a client (not over budget)."""
    from crawler.coverage import measure, pull_models, site_search
    if fetcher is not None:
        pull_models(conn, fetcher, brand_id, name, now=now)
        commit()
    searched = 0
    if client is not None and hasattr(client, "find_documents"):
        from crawler.gapfill import gap_fill
        searched = gap_fill(conn, client, brand=name, now=now, limit=GAP_SEARCHES_PER_RUN, after_search=commit)["searched"]
    sites = site_search(conn, brand_id, now=now)
    new = _rows(conn, "SELECT COUNT(DISTINCT u.document_id) FROM document_urls u JOIN pages p ON p.id = u.page_id "
                      "WHERE p.brand_id = %s AND u.document_id > %s", (brand_id, first_document))[0][0]
    return measure(conn, brand_id, run_id=run_id, new_documents=new, gap_searches=searched, site_searches=sites)


def _sync(conn):
    from crawler.control import sync
    sync(conn)


def _waiting_sites(conn, summary):
    """Sites found for a brand that wait for the user, with pages to read on them: nothing said so before 2026-12-27."""
    waiting = _rows(conn, "SELECT COUNT(*) FROM control.waiting_hosts WHERE start_pages > 0 AND answer IS NULL")[0][0]
    if waiting:
        summary["needs_you"].append(f"{waiting} website(s) the crawler found wait for your answer: admin page, Hosts tab")


def _find_websites(conn, client, summary, commit):
    """LIVE_CAMERA_CIRCLE D14: where brands publish, looked up first in a run, in the user's order, until the cap or
    the window runs out (measured 2026-11-22: ~25 s a brand, so prod's 246 waiting take ~1.7 h and ~$9, beside the
    workers, which spent ~$2.30 in a run's first 2 hours). Returns how many brands were looked up."""
    from crawler.clock import time_up
    from crawler.control import find_websites
    found = find_websites(conn, client, after_brand=commit, time_up=time_up)
    for name, decided, waiting in found:
        for host, state, reason in decided:
            _host_line(summary, name, host, state, reason)
        for host in waiting:
            summary["needs_you"].append(f"{name}: {host} (found by discovery) waits for your approval (automatic "
                                        "approval is off)")
    return len(found)


def _discover(conn, client, brand_id, name, summary):
    """A brand never discovered (one the admin page just added): find where it publishes, approve its own site (P19)."""
    from crawler.control import discover_brand
    decided, waiting = discover_brand(conn, client, brand_id, name)
    for host, state, reason in decided:
        _host_line(summary, name, host, state, reason)
    for host in waiting:
        summary["needs_you"].append(f"{name}: {host} (found by discovery) waits for your approval (automatic "
                                    "approval is off)")


def _misses(conn, client, embedder, now, commit):
    from crawler.misses import sort_misses, uncovered_brands
    done = sort_misses(conn, client=client, embedder=embedder, now=now, after_miss=commit)
    newly = done["uncovered_brand"]
    return {**done, "uncovered": uncovered_brands(conn) if newly else []}


def _retry_issues(conn, commit):
    from crawler.issues import retry
    return retry(conn, after_document=commit)


def _scan_issues(conn, now):
    """Scan, then write the fix list. Counts: open, new (first seen this run), fixed (by this scan)."""
    from crawler.issues import report, scan
    start = _rows(conn, "SELECT now() AT TIME ZONE 'UTC'")[0][0]
    fixed_before = _rows(conn, "SELECT COUNT(*) FROM parse_issues WHERE state = 'fixed'")[0][0]
    scan(conn)
    report(conn, now)
    return {"open": _rows(conn, "SELECT COUNT(*) FROM parse_issues WHERE state = 'open'")[0][0],
            "new": _rows(conn, "SELECT COUNT(*) FROM parse_issues WHERE first_seen_at >= %s", (now,))[0][0],
            "fixed": _rows(conn, "SELECT COUNT(*) FROM parse_issues WHERE state = 'fixed'")[0][0] - fixed_before,
            "scanned_at": start}


def _report_if_stale(conn, commit):
    from crawler.issues import report_if_stale
    written = report_if_stale(conn) is not None
    commit()
    return written


def _uploads(conn, commit):
    from crawler.uploads import process_uploads
    return process_uploads(conn, after_upload=commit)


def _hosts(conn, client, brand_id, name, over_budget, summary):
    """Settle last night's trials, then decide the hosts this brand's pages point at (P18). With judging off, the
    hosts waiting are listed for the user instead."""
    from crawler import hostjudge
    if not hostjudge.enabled(conn, brand_id):
        for host, evidence in sorted(hostjudge.candidates(conn, brand_id).items()):
            summary["needs_you"].append(f"{name}: {host} ({evidence['pdf_links']} PDF links) waits for your approval "
                                        "(automatic approval is off)")
        return
    _trials(conn, brand_id, name, summary)
    for host, state, reason in hostjudge.judge_hosts(conn, client, brand_id, use_ai=not over_budget):
        _host_line(summary, name, host, state, reason)


def _trials(conn, brand_id, name, summary):
    from crawler.hostjudge import evaluate_trials
    for host, state, reason, ask in evaluate_trials(conn, brand_id):
        _host_line(summary, name, host, state, reason, ask)


def _host_line(summary, name, host, state, reason, ask=True):
    words = {"own": "approved as its own site", "trial": "approved for a trial (PDFs only)", "confirmed": "confirmed (PDFs only)",
             "stopped": "stopped after its trial", "rejected": "not approved"}[state]
    summary["hosts"].append(f"{name}: {host} {words}: {reason}")
    if state == "stopped" and ask:
        summary["needs_you"].append(f"{name}: {host} was stopped after its trial ({reason}); `./crawl ok {host} "
                                    f"--brand \"{name}\"` approves it anyway")


def _workers(n, connect, make_fetcher, conn, commit, work, summary):
    """Starts n workers that take brands in turn, each on its own connection and fetcher, while the reader reads one
    PDF at a time. A worker that fails is reported; the others take its brands. Returns wait(): until all are done."""
    from crawler import textextract
    from crawler.fetch import Fetcher

    on_turn = {}  # worker number -> (when its brand's turn began, the brand), while it is on one

    def worker(number):
        mine = None
        try:
            mine = connect()
            done = commit if mine is conn else mine.commit

            def showing(name):  # the admin page's card for this worker (user 2026-11-06)
                if name:
                    on_turn[number] = (time.monotonic(), name)
                else:
                    on_turn.pop(number, None)
                _rows(mine, "INSERT INTO control.crawl_workers (worker, brand, since) VALUES (%s, %s, now() AT TIME "
                            "ZONE 'UTC') ON CONFLICT (worker) DO UPDATE SET brand = EXCLUDED.brand, since = "
                            "EXCLUDED.since", (number, name))
                done()

            work(mine, (make_fetcher or Fetcher)(mine), done, showing)
        except Exception as exc:
            summary["needs_you"].append(f"a crawl worker stopped: {exc.__class__.__name__}: {str(exc)[:200]}")
        finally:
            if mine is not None and mine is not conn:
                mine.close()

    textextract.limit_readers(1)
    # daemon: a worker left behind (below) never keeps the run's process from ending
    threads = [threading.Thread(target=worker, args=(k + 1,), name=f"crawl-{k + 1}", daemon=True) for k in range(n)]
    for t in threads:
        t.start()

    def wait():
        """Until every worker is done, or every one still going is stuck past its turn limit: those are left behind
        (their brands are picked up next run) and the run goes on to its closing steps."""
        try:
            give_up = (TURN_LIMIT + STUCK_GRACE).total_seconds()
            while True:
                going = [k + 1 for k, t in enumerate(threads) if t.is_alive()]
                if not going:
                    return
                now = time.monotonic()
                stuck = {k: on_turn[k] for k in going if k in on_turn and now - on_turn[k][0] > give_up}
                if len(stuck) == len(going):
                    for k, (since, name) in sorted(stuck.items()):
                        summary["needs_you"].append(
                            f"crawler {k} was stuck on {name} for {(now - since) / 3600:.1f} hours: the run went on "
                            f"without it ({name} is picked up next run; `docker kill -s USR1` on a stuck run shows where)")
                    return
                threads[going[0] - 1].join(timeout=min(5.0, give_up))
        finally:
            textextract.limit_readers(None)
    return wait


def _crawl(conn, fetcher, name, max_pages, link_checker, commit, run_id=None):
    from crawler.crawl import run
    from crawler.sitemaps import read_sitemaps
    read_sitemaps(conn, fetcher, name)
    commit()
    return run(conn, fetcher, brand=name, max_pages=max_pages, after_page=commit, link_checker=link_checker,
               run_id=run_id)


def _tag(conn, client, name, commit):
    """Send this brand's documents for tagging (and take in its answers already back). No wait: the next brand is
    crawled while the answers are out."""
    from crawler.extract import extract_pass
    done = extract_pass(conn, client, brand=name, after_document=commit)
    commit()
    return done.get("collected", 0)


def _out(conn):
    return dict(_rows(conn, "SELECT brand_id, COUNT(*) FROM pages WHERE ai_batch_id IS NOT NULL GROUP BY brand_id"))


def _collect_answers(conn, client, commit):
    """Take in the tagging answers back for any brand. Returns {brand_id: answers taken in}."""
    from crawler.extract import collect_pass
    before = _out(conn)
    collect_pass(conn, client, after_document=commit)
    commit()
    after = _out(conn)
    return {b: n - after.get(b, 0) for b, n in before.items() if after.get(b, 0) < n}


def _wait_for_answers(conn, client, commit, sleep, wait_seconds, poll_seconds):
    """Poll for the answers still out, for every brand at once, until they are in or the wait is over. At 6 AM the
    answers wait for the next run, paid for. Returns {brand_id: answers taken in}."""
    from crawler.clock import time_up
    came_back, waited = {}, 0
    while _out(conn) and waited < wait_seconds and not time_up():
        sleep(poll_seconds)
        waited += poll_seconds
        for brand_id, n in _collect_answers(conn, client, commit).items():
            came_back[brand_id] = came_back.get(brand_id, 0) + n
    return came_back


def _count_tagged(summary, names, came_back):
    for brand_id, n in came_back.items():
        row = summary["brands"].get(names.get(brand_id))
        if row is not None:
            row["tagged"] = (row.get("tagged") or 0) + n


def _prune(owner_connect):
    from crawler.kb import prune
    owner = owner_connect()
    try:
        gone = prune(owner)
        owner.commit()
        return gone
    finally:
        owner.close()


def _took(seconds):
    return f"{seconds / 3600:.1f} h" if seconds >= 3600 else f"{seconds / 60:.0f} min" if seconds >= 60 else f"{seconds:.0f} s"


def _report(summary, now):
    lines = [f"Crawler run {summary['run_id']}, started {now:%Y-%m-%d %H:%M} UTC"]
    if summary.get("interrupted_runs"):
        lines.append(f"(finishing what {summary['interrupted_runs']} interrupted run(s) left)")
    for name, b in summary["brands"].items():
        lines.append(f"{name}: fetched {b['fetched']}, unchanged {b['not_modified']}, failed {b['failed']}, refused "
                     f"{b['refused']}; tagged {b['tagged']}, still with the AI {b['waiting_for_ai']}; AI this month "
                     f"${b['spent_this_month']:.2f}" + (" (over budget)" if b["over_budget"] else ""))
        cov = b.get("coverage")
        if cov:
            share = f"{cov['covered']} of {cov['families']} listed model families have a manual" if cov["families"] \
                else "no public model list names its models"
            lines.append(f"  coverage: {share}; searches {cov['gap_searches']} web, {cov['site_searches']} site; "
                         f"phase {cov['phase'].replace('_', ' ')}")
    waiting = summary.get("waiting_for_tomorrow") or []
    if waiting:
        from crawler.clock import stop_words
        when = stop_words(summary["stop_at"]) if summary.get("stop_at") else "the stop time"
        lines.append(f"Stopped at {when}: {len(waiting)} brand(s) wait for tomorrow and go first then: "
                     + ", ".join(waiting[:20]) + (f" and {len(waiting) - 20} more" if len(waiting) > 20 else ""))
    up = summary.get("uploads") or {}
    if any(up.values()):
        lines.append(f"Uploads: added {up['added']}, already had {up['already_had']}, rejected {up['rejected']}")
    lines.append(f"Library: manuals added {summary['documents_added']}, retired by newer versions "
                 f"{summary['documents_retired']}, sections built {summary['sections_built']}, embedded "
                 f"{summary['embedded']}" + (f", pruned {summary['pruned']['sections']} old sections"
                                              if summary.get("pruned") else ""))
    misses = summary.get("misses") or {}
    if summary.get("websites_found"):
        lines.append(f"Websites looked up first: {summary['websites_found']} brand(s) (missed by Breeze, never looked "
                     "up, or due their 90-day recheck)")
    if any(misses.get(k) for k in ("uncovered_brand", "brand_added", "close_brand", "no_manual", "search_missed",
                                   "not_in_manuals", "repeat")):
        lines.append(f"Breeze misses sorted: {misses['no_manual']} model(s) with no manual (searched), "
                     f"{misses['search_missed']} answered by a manual search missed (new eval questions), "
                     f"{misses['not_in_manuals']} not in the manuals, {misses.get('brand_added', 0)} new brand(s) "
                     f"added, {misses.get('close_brand', 0)} close to a brand we have (waiting for you), "
                     f"{misses['uncovered_brand']} not a brand name, {misses['repeat']} repeats; "
                     f"{misses['waiting']} wait for tomorrow")
    issues = summary.get("issues") or {}
    if issues.get("open") or issues.get("fixed"):
        lines.append(f"Parse issues: {issues['open']} open ({issues['new']} new this run), {issues['fixed']} fixed by "
                     "code changes; `./crawl issues` writes the fix list for Claude")
    if summary.get("hosts"):
        lines.append("Hosts decided by the crawler:")
        lines += [f"- {line}" for line in summary["hosts"]]
    for words, seconds in (("in brands' turns", summary.get("seconds_all_brands")),
                           ("in the run's own steps", summary.get("seconds"))):
        longest = sorted((seconds or {}).items(), key=lambda kv: -kv[1])[:12]
        if any(took >= 1 for _, took in longest):
            lines.append(f"Time {words}: " + ", ".join(f"{kind} {_took(took)}" for kind, took in longest if took >= 1))
    lines.append(f"AI spent: ${summary['ai_spent']:.4f} this run, ${summary['ai_spent_month']:.2f} this month")
    lines.append("Needs you: " + ("nothing" if not summary["needs_you"] else ""))
    lines += [f"- {line}" for line in summary["needs_you"]]
    return "\n".join(lines) + "\n"


def _write_report(run_id, text):
    folder = os.environ.get("DOCS_DIR")
    if not folder:
        return
    try:
        os.makedirs(os.path.join(folder, ".runs"), exist_ok=True)
        with open(os.path.join(folder, ".runs", f"run-{run_id}.txt"), "w", encoding="utf-8") as handle:
            handle.write(text)
    except OSError:
        pass  # the crawl.runs row has the same report
