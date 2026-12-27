"""A page reached through a redirect is one page, asked for once (2026-12-26, sweep finding F9).

Prod: every Toshiba fetch took 23 s against the 10 s gap because each page was two requests (toshiba.com/tic/model/X
redirects to product-model-search/?model_number=X), and the target, linked from its own page, then waited to be fetched
again: all 3,805 pages waiting were already read. Turbo Air's /compare/N links (6,680) redirect back to a category page
already read, which was downloaded again each time.

Each test runs in a transaction that is rolled back (world fixture)."""
from p11support import crawl, paths, serve, serve_pdf, start, world  # noqa: F401  (world is a fixture)
from p3support import q


def _moves(world, path, to):
    world.site.route(path, b"", status=302, headers={"Location": to}, host="ruud.test")


def _page(world, path):
    return q(world.conn, "SELECT fetch_state, extraction_status, next_check_at IS NOT NULL FROM pages WHERE brand_id = %s "
                         "AND url = %s", (world.brand_id, world.url("ruud.test", path)))[0]


def test_the_target_of_a_redirect_is_not_fetched_again_under_its_own_address(world):
    serve(world, "/start", "/model/a")
    _moves(world, "/model/a", "/search?model=a")
    serve(world, "/search?model=a", "/search?model=a", "/part/x")  # the page links to itself, as Toshiba's do
    serve(world, "/part/x")
    start(world, "/start")
    crawl(world)
    world.clock.advance(12 * 3600)
    crawl(world)
    assert paths(world).count("/search?model=a") == 1
    assert _page(world, "/search?model=a")[0] == "fetched"
    assert "/part/x" in paths(world)  # its links are still followed


def test_a_redirect_to_a_page_already_read_is_not_downloaded_again(world):
    serve(world, "/start", "/list", "/list/compare/1", "/list/compare/2", "/list/compare/3")
    serve(world, "/list", "/part/x")
    serve(world, "/part/x")
    for n in (1, 2, 3):
        _moves(world, f"/list/compare/{n}", "/list")
    start(world, "/start")
    crawl(world)
    hits = paths(world)
    assert hits.count("/list") == 1
    assert all(f"/list/compare/{n}" in hits for n in (1, 2, 3))
    assert _page(world, "/list/compare/2") == ("fetched", "skipped", True)  # not due again for a month, nothing to read


def test_a_redirect_to_a_known_page_gives_it_the_steps_the_link_had(world):
    # /list was read at its last step (its links not followed); /short reaches it with steps to spare
    serve(world, "/start", "/a")
    serve(world, "/a", "/list")
    serve(world, "/list", "/part/x")
    serve(world, "/part/x")
    start(world, "/start", depth=2)
    crawl(world)
    assert "/part/x" not in paths(world)
    _moves(world, "/short", "/list")
    start(world, "/short", depth=2)
    crawl(world)
    assert paths(world).count("/list") == 1
    assert "/part/x" in paths(world)


def test_a_redirect_to_a_known_page_that_is_due_reads_it(world):
    serve(world, "/list")
    start(world, "/list")
    crawl(world)
    world.clock.advance(31 * 86400)
    _moves(world, "/new", "/list")
    q(world.conn, "UPDATE start_urls SET status = 'stopped' WHERE brand_id = %s RETURNING 1", (world.brand_id,))
    start(world, "/new")
    crawl(world)
    assert paths(world) == ["/list", "/new", "/list"]


def test_a_redirect_to_a_known_pdf_still_downloads_it(world):
    # the PDF's document records every address it was found at, so it is read as before
    serve(world, "/start", "/manual.pdf", "/latest")
    serve_pdf(world, "/manual.pdf")
    _moves(world, "/latest", "/manual.pdf")
    start(world, "/start")
    crawl(world)
    assert paths(world).count("/manual.pdf") == 2
