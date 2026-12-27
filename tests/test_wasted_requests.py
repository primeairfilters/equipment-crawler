"""Requests that can only end the same way (prod 2026-12-27: 7,177 addresses answered with a type the crawler cannot use, 3
of them ever read; Yaskawa's 53-minute turn in run 88 was 283 requests, 278 of them these)."""
from datetime import timedelta

import pytest

from p11support import crawl, paths, serve, start, world  # noqa: F401
from test_work_list import DAY


@pytest.mark.parametrize("url", [
    "https://www.yaskawa.com/delegate/getAttachment?documentId=900-011-336&cmd=documents&documentName=900-011-336_SJME.dxf",
    "https://www.yaskawa.com/delegate/getAttachment?documentName=SOLID-STP-SGT1FA1.zip&cmd=documents",
    "https://portal.scotsman-ice.com/ResourceCenter/Files/GetFile/Launch%20Kit%20-%20Mar.%202021.zip/964"])
def test_a_drawing_or_archive_named_inside_the_address_is_skipped(url):
    from crawler.rules import decide, is_not_document
    assert is_not_document(url)
    decision = decide(url, "Download", keywords=[])
    assert (decision.verdict, decision.state) == ("skip", "skipped_rule")


@pytest.mark.parametrize("url", [
    "https://www.captiveaire.com/SubmittalDrawing.asp?lprint=1&img=HVLS_Purlin.png",  # a real web page on prod
    "https://a.test/getAttachment?documentName=manual.pdf", "https://a.test/get?file=RA15AZ.pdf&thumb=x.zip",
    "https://a.test/products/no.step/ra15az", "https://a.test/v1.7z-notes/page", "https://a.test/GetFile/manual.pdf/964"])
def test_other_addresses_with_a_file_name_inside_are_not_skipped_by_it(url):
    from crawler.rules import is_not_document
    assert not is_not_document(url)


def one_page(world, **answer):
    start(world)
    serve(world, "/start", "/get/products/ra15")
    world.site.route("/get/products/ra15", b"PK zip", **answer)


def test_an_unusable_type_is_asked_again_after_30_days_not_1(world):
    one_page(world, headers={"Content-Type": "application/x-zip-compressed"})
    crawl(world)
    for days in (2, 4, 8):
        world.clock.advance(days * DAY)
        crawl(world)
    assert paths(world).count("/get/products/ra15") == 1
    world.clock.advance(20 * DAY)
    crawl(world)
    assert paths(world).count("/get/products/ra15") == 2


def test_a_site_error_is_still_asked_again_the_next_day(world):  # guard
    one_page(world, status=404)
    crawl(world)
    world.clock.advance(2 * DAY)
    crawl(world)
    assert paths(world).count("/get/products/ra15") == 2


@pytest.mark.parametrize("url, other", [
    ("https://www.ikea.com/sitemaps/prod-de-DE_1.xml", True), ("https://www.ikea.com/sitemaps/edit-eu-ES_1.xml", True),
    ("https://www.siemens.com/sitemaps/sitemap-nl-nl.xml", True), ("https://www.faberspa.com/et-ee/sitemap_articles_1.xml", True),
    ("https://support.industry.siemens.com/cs/sitemap.Product.de.5.xml", True),
    ("https://www.ikea.com/sitemaps/prod-en-US_1.xml", False), ("https://www.ikea.com/sitemaps/cat-en-DE_1.xml", False),
    ("https://a.test/sitemap.xml", False), ("https://a.test/post-sitemap.xml", False), ("https://a.test/sitemap-1.xml", False),
    ("https://a.test/sitemap-no-us.xml", False), ("https://support.industry.siemens.com/cs/sitemap.Product.en.5.xml", False)])
def test_a_sitemap_named_for_another_language(url, other):
    from crawler.language import foreign_sitemap
    assert foreign_sitemap(url) is other


def test_the_sitemaps_of_other_languages_are_not_asked_for(world):
    from crawler.sitemaps import read_sitemaps
    start(world, "/shop/start")
    serve(world, "/shop/start")
    xml = {"Content-Type": "application/xml"}
    world.site.route("/robots.txt", f"Sitemap: {world.url('ruud.test', '/index.xml')}".encode())
    maps = "".join(f"<sitemap><loc>{world.url('ruud.test', p)}</loc></sitemap>" for p in ("/prod-de-DE_1.xml", "/prod-en-US_1.xml"))
    world.site.route("/index.xml", f"<sitemapindex>{maps}</sitemapindex>".encode(), headers=xml)
    for path in ("/prod-de-DE_1.xml", "/prod-en-US_1.xml"):
        world.site.route(path, f"<urlset><url><loc>{world.url('ruud.test', '/shop' + path[:8])}</loc></url></urlset>".encode(), headers=xml)
    crawl(world)
    read_sitemaps(world.conn, world.fetcher(), world.brand)
    assert "/prod-en-US_1.xml" in paths(world) and "/prod-de-DE_1.xml" not in paths(world)


XML = {"Content-Type": "application/xml"}


def test_a_sitemap_named_without_its_site_is_read(world):
    """Manitowoc Ice (17 of them), Cafe, Marvair and Legrand write 'Sitemap: /sitemap.xml' (prod 2026-12-27): never read."""
    from crawler.sitemaps import read_sitemaps
    start(world, "/shop/start")
    serve(world, "/shop/start")
    world.site.route("/robots.txt", b"Sitemap: /s.xml")
    world.site.route("/s.xml", f"<urlset><url><loc>{world.url('ruud.test', '/shop/a')}</loc></url></urlset>".encode(), headers=XML)
    crawl(world)
    assert read_sitemaps(world.conn, world.fetcher(), world.brand) == 1


def test_a_sitemap_that_redirects_to_a_site_not_approved_is_not_asked_for_every_turn(world):
    from crawler.sitemaps import read_sitemaps
    start(world, "/shop/start")
    serve(world, "/shop/start")
    world.site.route("/robots.txt", f"Sitemap: {world.url('ruud.test', '/s.xml')}".encode())
    world.site.route("/s.xml", b"", status=302, headers={"Location": "https://other.example/s.xml"})
    crawl(world)
    for _ in range(3):
        read_sitemaps(world.conn, world.fetcher(), world.brand)
        world.clock.advance(DAY)
    assert paths(world).count("/s.xml") == 1
    world.clock.advance(31 * DAY)
    read_sitemaps(world.conn, world.fetcher(), world.brand)
    assert paths(world).count("/s.xml") == 2
