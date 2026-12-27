"""Documents the crawler did not see (prod 2026-12-27, brands showing 0 manuals): PDFs that are not in a plain link, PDFs a
site lists though no start address is on it, and bot checks that came with status 200 and were kept as pages read."""
import pytest

from p11support import HTML, crawl, paths, serve, serve_pdf, start, state, world  # noqa: F401
from test_work_list import DAY

BLUE_STAR = """<table><tr onclick="navigateTo('/media/Tier 4 Line/VD250_SpecSheet.pdf');"><td>VD250 Spec Sheet</td></tr></table>"""
AVANTI = ('<div><img src="https://cdn.test/PDF-Download.png" data-mce-src="https://images.test/up/s--y1--/7070.pdf"></div>'
          '<a href="/manual.pdf">Manual</a>')


def links(html, base="https://a.test/x/"):
    from crawler.crawl import extract_links
    return extract_links(html.encode(), base)


def test_a_pdf_opened_by_a_click_on_a_row_is_a_link():
    assert links(BLUE_STAR) == [("https://a.test/media/Tier 4 Line/VD250_SpecSheet.pdf", "VD250 Spec Sheet")]


def test_a_pdf_named_in_a_data_attribute_is_a_link_and_plain_links_stay_first():
    assert [u for u, _ in links(AVANTI)] == ["https://a.test/manual.pdf", "https://images.test/up/s--y1--/7070.pdf"]


@pytest.mark.parametrize("html", [
    '<img alt="manual.pdf" src="/icon.png">', '<p title="see manual.pdf">x</p>', '<img src="/thumbs/manual.pdf.png">',
    '<p>manual.pdf</p>', '<tr onclick="track(\'open pdf\')"><td>a</td></tr>', '<b data-x="javascript:open.pdf">x</b>'])
def test_words_that_only_mention_a_pdf_are_not_links(html):
    assert links(html) == []


def test_a_pdf_in_a_frame_is_a_link():
    assert [u for u, _ in links('<iframe src="/m/a.pdf#page=2"></iframe><object data="/m/b.pdf"></object>')] == [
        "https://a.test/m/a.pdf", "https://a.test/m/b.pdf"]


SCENE7 = "https://s7d9.scene7.com/is/content/AlliedAir/RESI_AIRHANDLERS_7AHW_INSTALLATIONMANUALpdf"


@pytest.mark.parametrize("url, pdf", [
    (SCENE7, True), ("https://s7d2.scene7.com/is/content/Caterpillar/CM20180810-32210-18870", True),
    ("https://s7d2.scene7.com/is/image/Caterpillar/CM20180810", False), ("https://a.test/is/content/x/y", False),
    ("https://s7d2.scene7.com/is/content/Cat/clip.mp4", False), ("https://notscene7.com/is/content/Cat/x", False)])
def test_a_scene7_content_address_is_a_pdf_link(world, url, pdf):
    from crawler.rules import PDF_LINK_SQL, is_pdf_link
    assert is_pdf_link(url) is pdf
    assert world.one("SELECT " + PDF_LINK_SQL.format("x.u") + " FROM (SELECT %s::text AS u) x", (url,))[0][0] is pdf


def test_a_pdf_with_spaces_in_its_address_is_downloaded(world):
    start(world)
    world.site.route("/start", BLUE_STAR.encode(), headers=HTML)
    serve_pdf(world, "/media/Tier%204%20Line/VD250_SpecSheet.pdf")
    crawl(world)
    assert sum("VD250" in p for p in paths(world)) == 1


def test_a_page_read_with_the_old_rule_gives_its_pdfs_at_its_next_check(world, monkeypatch):
    import crawler.crawl
    start(world)
    world.site.route("/start", BLUE_STAR.encode(), headers=HTML)
    serve_pdf(world, "/media/Tier%204%20Line/VD250_SpecSheet.pdf")
    monkeypatch.setattr(crawler.crawl, "_named_pdfs", lambda tree: [])
    crawl(world)
    assert not any("VD250" in p for p in paths(world))
    monkeypatch.undo()
    world.clock.advance(31 * DAY)
    crawl(world)
    assert sum("VD250" in p for p in paths(world)) == 1


# ---------------------------------------------------------------- PDFs listed by a site with no start address

XML = {"Content-Type": "application/xml"}


def _listed(world, monkeypatch, host, *found):
    import crawler.sitemaps
    monkeypatch.setattr(crawler.sitemaps, "_home", lambda h, scheme="http": world.url(h, "/"))
    start(world, "/shop/start")
    serve(world, "/shop/start")
    crawl(world)
    world.approve(host)
    world.site.route("/robots.txt", f"Sitemap: {world.url(host, '/s.xml')}".encode(), host=host)
    locs = "".join(f"<url><loc>{world.url(host, p)}</loc></url>" for p in found)
    world.site.route("/s.xml", f"<urlset>{locs}</urlset>".encode(), headers=XML, host=host)


def _read(world):
    from crawler.sitemaps import read_sitemaps
    read_sitemaps(world.conn, world.fetcher(), world.brand)
    return {r[0].split("/", 3)[3] for r in world.one(
        "SELECT url FROM start_urls WHERE brand_id = %s AND found_by = 'sitemap'", (world.brand_id,))}


def test_an_approved_site_with_no_start_address_gives_the_pdfs_it_lists(world, monkeypatch):
    """assets.lutron.com lists 9,576 PDFs and was never asked."""
    _listed(world, monkeypatch, "assets.ruud.test", "/a/one.pdf", "/a/two three.pdf", "/about", "/a/fr.pdf")
    assert _read(world) == {"a/one.pdf", "a/two three.pdf"}
    serve_pdf(world, "/a/one.pdf", host="assets.ruud.test")
    serve_pdf(world, "/a/two%20three.pdf", host="assets.ruud.test")
    crawl(world)
    assert {"/a/one.pdf", "/a/two%20three.pdf"} <= set(paths(world))


def test_a_parent_company_s_list_gives_only_the_pdfs_that_name_the_brand(world, monkeypatch):
    _listed(world, monkeypatch, "parent.test", "/docs/ruud-door.pdf", "/docs/other-door.pdf")
    assert _read(world) == {"docs/ruud-door.pdf"}


def test_a_site_with_no_start_address_is_asked_once_in_30_days(world, monkeypatch):
    _listed(world, monkeypatch, "assets.ruud.test", "/a/one.pdf")
    asked = lambda: sum(r["path"] == "/robots.txt" and r["host"].startswith("assets.") for r in world.site.requests)
    for _ in range(3):
        _read(world)
        world.clock.advance(2 * DAY)
    assert asked() == 1
    world.clock.advance(31 * DAY)
    _read(world)
    assert asked() == 2


def test_a_site_that_only_answers_http_is_asked_that_way(world, monkeypatch):
    _listed(world, monkeypatch, "assets.ruud.test", "/a/one.pdf")
    import crawler.sitemaps
    monkeypatch.setattr(crawler.sitemaps, "_home", lambda h, scheme="https": world.url(h, "/").replace("http:", scheme + ":", 1))
    assert _read(world) == {"a/one.pdf"}


def test_a_site_approved_for_pdfs_only_is_not_asked_for_its_list(world, monkeypatch):
    """A document host the crawler approved itself, perhaps on trial, holds other companies' files too."""
    _listed(world, monkeypatch, "assets.ruud.test", "/a/one.pdf")
    world.one("UPDATE brand_domains SET scope = 'pdf' WHERE brand_id = %s AND host = 'assets.ruud.test' RETURNING 1", (world.brand_id,))
    assert _read(world) == set()
    assert not any(r["host"].startswith("assets.") for r in world.site.requests)


# ---------------------------------------------------------------- bot checks

INCAPSULA = (b'<html><head><META NAME="robots" CONTENT="noindex,nofollow"><script src="/_Incapsula_Resource?SWJIYLWA=5074">'
             b'</script><body></body></html>')
CAPTCHA = b"<html><title>Bot Verification</title><script>document.getElementById('lsrecaptcha-form').submit()</script></html>"


@pytest.mark.parametrize("body", [INCAPSULA, CAPTCHA])
def test_a_bot_check_is_not_a_page_that_was_read(world, body):
    start(world)
    world.site.route("/start", body, headers=HTML)
    crawl(world)
    row = world.one("SELECT fetch_state, fail_reason, content_sha FROM pages WHERE brand_id = %s", (world.brand_id,))[0]
    assert tuple(row) == ("failed", "bot_check", None)


def test_a_real_page_that_loads_the_same_script_is_read(world):  # guard: a protected site's own pages carry it too
    start(world)
    world.site.route("/start", INCAPSULA.replace(b"<body>", b"<body>" + b"<p>Furnaces and heat pumps</p>" * 400), headers=HTML)
    crawl(world)
    assert state(world, "/start")[0] == "fetched"


def test_a_site_that_answers_with_bot_checks_is_left_after_five(world):
    for n in range(12):
        start(world, f"/p{n}")
        world.site.route(f"/p{n}", INCAPSULA, headers=HTML)
    world.approve("docs.ruud.test")
    start(world, "/ok", host="docs.ruud.test")
    serve(world, "/ok", host="docs.ruud.test")
    crawl(world)
    asked = [p for p in paths(world) if p.startswith("/p")]
    assert len(asked) == 5 and "/ok" in paths(world)


def test_a_page_between_two_bot_checks_starts_the_count_again(world):
    for n in range(9):
        start(world, f"/p{n}")
        world.site.route(f"/p{n}", INCAPSULA, headers=HTML) if n != 4 else serve(world, f"/p{n}")
    crawl(world)
    assert len([p for p in paths(world) if p.startswith("/p")]) == 9
