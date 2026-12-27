"""The same PDF under a new code in its address is not downloaded again.

Prod 2026-12-27: 191,534 PDF addresses for 139,916 files. About 24,000 of the extras differ only in a part of the
address that never changes the file: Mammoth's and Nortek's `lgt` (a new one on every page view, 15,000 downloads),
Armstrong's `display`, American Standard's `refresh`. The crawler learns those parts from the fingerprints (content_sha)
of what it has: 100% of the groups agree for them, 15-98% for parts that choose the document (docuid, documentId)."""
from p11support import crawl, paths, serve, start, state, world  # noqa: F401
from datetime import timedelta

from test_work_list import DAY, HOUR

HOUR_ = timedelta(hours=1)


def group(n, same=True, k=2):
    return [(f"https://a.test/f{i}.pdf?docuid={i}&lgt={i}{j}", f"sha{i}" if same else f"sha{i}{j}")
            for i in range(n) for j in range(k)]


def test_a_part_that_never_changes_the_file_is_learned():
    from crawler.samefile import file_key, learn
    codes = learn(group(5))
    assert codes == {"a.test": {"lgt"}}
    assert file_key("https://a.test/f1.pdf?docuid=1&lgt=99", codes) == file_key("https://a.test/f1.pdf?lgt=7&docuid=1", codes)
    assert file_key("https://a.test/f1.pdf?docuid=2&lgt=99", codes) != file_key("https://a.test/f1.pdf?docuid=1&lgt=99", codes)
    assert file_key("https://a.test/f1.pdf?docuid=1", codes) == file_key("https://a.test/f1.pdf?docuid=1&lgt=5", codes)
    assert file_key("https://b.test/f1.pdf?lgt=99", codes) is None  # learned per site


def test_a_part_that_chooses_the_file_is_not():
    from crawler.samefile import learn
    assert learn(group(5, same=False)) == {}
    assert learn(group(4)) == {}  # too few to tell
    assert learn(group(40) + [("https://a.test/z.pdf?docuid=z&lgt=1", "x"), ("https://a.test/z.pdf?docuid=z&lgt=2", "y")]) == {}
    one_script = [(f"https://a.test/get?id={i}", f"sha{i}") for i in range(50)]
    assert learn(one_script) == {}


def coded(world, code, n=6):
    """/start links n files, each with this visit's code. Every address answers with its file, like Nordyne's."""
    links = [f"/f{i}.pdf?docuid={i}&lgt={code}" for i in range(n)]
    serve(world, "/start", *links)


def files(world, n=6):
    from p11support import serve_pdf
    for i in range(n):
        serve_pdf(world, f"/f{i}.pdf")


def downloads(world):
    return len([p for p in paths(world) if ".pdf" in p])


def twice_read(world):
    """Two visits with two codes: the crawler has seen each file twice, enough to learn."""
    start(world)
    files(world)
    for code in ("a1", "b2"):
        coded(world, code)
        crawl(world)
        with world.conn.cursor() as cur:  # the page that links them is due, its files are not
            cur.execute("UPDATE pages SET next_check_at = %s WHERE brand_id = %s AND NOT is_pdf",
                        (world.clock.now(), world.brand_id))
        world.clock.advance(HOUR)
    assert downloads(world) == 12


def test_a_known_file_under_a_new_code_is_not_downloaded(world):
    twice_read(world)
    coded(world, "c3", n=7)  # and one file it has never seen
    from p11support import serve_pdf
    serve_pdf(world, "/f6.pdf")
    crawl(world)
    assert downloads(world) == 13 and paths(world)[-1].startswith("/f6.pdf")
    assert world.one("SELECT COUNT(*) FROM pages WHERE brand_id = %s AND url LIKE '%%lgt=c3'", (world.brand_id,))[0][0] == 1


def test_each_file_is_still_checked_once_a_month_under_the_newest_code(world):
    twice_read(world)
    world.clock.advance(31 * DAY)
    coded(world, "d4")
    before = downloads(world)
    crawl(world)
    assert downloads(world) - before == 6  # not 12 (both stored addresses) and not 18 (the new ones too)
    newest = "SELECT COUNT(*) FROM pages WHERE brand_id = %s AND is_pdf AND url LIKE '%%lgt=d4' AND fetched_at = next_check_at - interval '30 days' AND fetched_at >= %s"
    assert world.one(newest, (world.brand_id, world.clock.now() - 10 * HOUR_))[0][0] == 6  # an old code may have run out
    due = "SELECT COUNT(*) FROM pages WHERE brand_id = %s AND is_pdf AND next_check_at <= %s"
    crawl(world)
    assert downloads(world) - before == 6
    assert world.one(due, (world.brand_id, world.clock.now()))[0][0] == 0  # none left looking late


def test_a_file_waiting_under_two_codes_is_downloaded_once(world):
    twice_read(world)
    from p11support import serve_pdf
    serve_pdf(world, "/f9.pdf")
    serve(world, "/start", "/f9.pdf?docuid=9&lgt=e5", "/f9.pdf?docuid=9&lgt=f6")
    before = downloads(world)
    crawl(world)
    assert downloads(world) - before == 1
