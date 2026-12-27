"""Pages one step past the depth limit that link to a manual are re-read when due, and a PDF new on them is taken.

Prod 2026-12-27: 1,729 pages on 26 brands, read in October and November, were weeks late: the work list (2026-12-06)
left every web page past the limit out. On the nine brands checked, about 219 of 1,601 link to a document (Continental
124, CrownTonka 75); a manual added to one of those was never found. The others lead to none and stay left out."""
import pytest

from p11support import crawl, paths, serve, serve_pdf, start, state, world  # noqa: F401
from test_work_list import DAY, _set


def a_page_past_the_limit(world, *links):
    """/start -> /model, read before, then counted one step past the limit, as the old walk left such pages."""
    start(world)
    serve(world, "/start", "/model")
    serve(world, "/model", *links)
    crawl(world)
    _set(world, "/model", "steps_left = -1")
    serve(world, "/start")  # nothing links it any more, so no link raises its steps again
    world.clock.advance(31 * DAY)


def steps(world, path):
    return world.one("SELECT steps_left FROM pages WHERE brand_id = %s AND url = %s",
                     (world.brand_id, world.url("ruud.test", path)))[0][0]


def test_a_late_page_past_the_limit_with_a_manual_is_read_again_and_its_new_pdf_is_taken(world):
    serve_pdf(world, "/sheet.pdf")
    a_page_past_the_limit(world, "/sheet.pdf")
    serve_pdf(world, "/new.pdf")
    serve(world, "/deeper")
    serve(world, "/model", "/sheet.pdf", "/new.pdf", "/deeper")
    crawl(world)
    assert paths(world).count("/model") == 2
    assert paths(world).count("/new.pdf") == 1 and state(world, "/new.pdf")[0] == "fetched"
    assert "/deeper" not in paths(world) and state(world, "/deeper")[0] == "beyond_depth"  # the limit holds for pages
    crawl(world)  # read now, so not due: not asked again
    assert paths(world).count("/model") == 2


def test_a_late_page_past_the_limit_with_no_manual_is_left_alone(world):  # guard
    serve(world, "/other")
    a_page_past_the_limit(world, "/other")
    crawl(world)
    assert paths(world).count("/start") == 2 and paths(world).count("/model") == 1


def test_a_redirect_from_a_page_past_the_limit_gives_its_target_no_more_steps(world):
    serve_pdf(world, "/sheet.pdf")
    serve(world, "/target")
    a_page_past_the_limit(world, "/sheet.pdf", "/target")
    _set(world, "/target", "steps_left = -1, next_check_at = next_check_at + interval '60 days'")
    world.site.route("/model", b"", status=301, headers={"Location": world.url("ruud.test", "/target")})
    crawl(world)
    assert paths(world).count("/model") == 2
    assert paths(world).count("/target") == 1  # known: not downloaded again
    assert steps(world, "/target") == -1


@pytest.mark.parametrize("skipped", ["user", "rule"])
def test_a_page_past_the_limit_that_was_skipped_stays_skipped(world, skipped):  # guard
    serve_pdf(world, "/sheet.pdf")
    a_page_past_the_limit(world, "/sheet.pdf")
    _set(world, "/model", "decision = 'skip', decided_by = %s", (skipped,))
    crawl(world)
    assert paths(world).count("/model") == 1
