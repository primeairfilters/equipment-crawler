"""Websites the AI found for a brand that no one approved (user, 2026-12-27: "Its not even possible to approve a host in
the host tab"). On prod 207 sites on 131 brands waited with nobody told; 23 brands had no manual at all because of it.

- The brand's own site is recognised with a hyphen (weil-mclain.com), an umlaut (hoermann.com) or a short name and a
  plain word (tkodoors.com), and sites found earlier are looked at again at every run's start. No AI.
- The rest are listed for the admin page (control.waiting_hosts) and answered there (control.host_answers): all, near
  (a parent company's site: only the start pages, what they link to, pages that name the brand, and their PDFs) or no.

Fake web server, `_testing`, one rolled-back transaction per test. No network and no key."""
import pytest

from p11support import crawl, paths, serve, serve_pdf, start, world  # noqa: F401  (world is a fixture)
from p3support import q
from test_admin_start_pages import admin_conn  # noqa: F401  (a fixture)
from test_p1_users import refused

SHARED = "shared.test"


def _waits(world, host, scope="all"):
    q(world.conn, "INSERT INTO brand_domains (brand_id, host, status, found_by, scope, evidence_url) "
                  "VALUES (%s, %s, 'waiting', 'ai', %s, 'https://seen.test/here')", (world.brand_id, host, scope))


def _on_the_page(world):
    """The world's brand as a row of the admin page. Returns its id there."""
    found = q(world.conn, "SELECT id FROM control.brands WHERE crawl_brand_id = %s", (world.brand_id,))
    if found:
        return found[0][0]
    return q(world.conn, "INSERT INTO control.brands (name, crawl_brand_id) SELECT name, id FROM brands WHERE id = %s "
                         "RETURNING id", (world.brand_id,))[0][0]


def _answer(world, host, answer):
    q(world.conn, "INSERT INTO control.host_answers (brand_id, host, answer, added_by) VALUES (%s, %s, %s, 'me@test')",
      (_on_the_page(world), host, answer))


def _sync(world):
    from crawler.control import sync
    sync(world.conn)


def _domain(world, host):
    return q(world.conn, "SELECT status, scope FROM brand_domains WHERE brand_id = %s AND host = %s",
             (world.brand_id, host))[0]


def _decision(world, host):
    rows = q(world.conn, "SELECT state, decided_by FROM host_decisions WHERE brand_id = %s AND host = %s",
             (world.brand_id, host))
    return rows[0] if rows else None


# ---------------------------------------------------------------- the brand's own site

@pytest.mark.parametrize("brand, host", [  # all waiting on prod 2026-12-27
    ("Weil-McLain", "www.weil-mclain.com"), ("U-Line", "www.u-line.com"), ("Hi-Velocity", "www.hi-velocity.com"),
    ("Master-Bilt", "master-biltmicrosite.com"), ("Leroy-Somer", "www.leroy-somer.com"),
    ("SEW-Eurodrive", "download.sew-eurodrive.com"), ("Hörmann", "www.hormann.co.uk"), ("Hörmann", "www.hoermann.com"),
    ("TKO", "tkodoors.com"), ("MTU", "www.mtu-solutions.com")])
def test_a_brand_s_own_site_is_recognised(brand, host):
    from crawler.control import own_site
    assert own_site(brand, host)


@pytest.mark.parametrize("brand, host", [
    ("Fleck", "www.pentair.com"), ("Square D", "www.se.com"), ("U-Line", "files.bbystatic.com"),
    ("Hörmann", "www.thegaragedoorcentre.co.uk"), ("LG", "www.lgcorp-reviews.com"), ("LG", "www.lgdoors.com"),
    ("Blueridge", "www.alpinehomeair.com"), ("Rolls-Royce Power Systems", "www.mtu-solutions.com")])
def test_another_company_s_site_is_not(brand, host):
    from crawler.control import own_site
    assert not own_site(brand, host)


def _renamed(world, name):
    q(world.conn, "UPDATE brands SET name = %s, name_key = lower(%s) WHERE id = %s", (name, name, world.brand_id))
    world.brand = name


def test_an_own_site_found_earlier_is_approved_at_the_next_run_s_start(world):
    _renamed(world, "Zor-Bexline")
    _waits(world, "www.zor-bexline.test")
    _waits(world, "www.parent.test")
    _sync(world)
    assert _domain(world, "www.zor-bexline.test") == ("approved", "all")
    assert _decision(world, "www.zor-bexline.test") == ("confirmed", "rule")
    assert _domain(world, "www.parent.test")[0] == "waiting"


def test_it_still_waits_with_automatic_approval_off(world):
    _renamed(world, "Zor-Bexline")
    _waits(world, "www.zor-bexline.test")
    q(world.conn, "UPDATE control.brands SET auto_hosts = false WHERE id = %s", (_on_the_page(world),))
    _sync(world)
    assert _domain(world, "www.zor-bexline.test")[0] == "waiting"


# ---------------------------------------------------------------- the list and the answers

def test_the_page_lists_what_waits_and_who_else_uses_it(world):
    _waits(world, SHARED)
    start(world, "/brand", host=SHARED)
    other = q(world.conn, "INSERT INTO brands (name, name_key) VALUES ('Zz Parent Co', 'zz parent co') RETURNING id")[0][0]
    q(world.conn, "INSERT INTO brand_domains (brand_id, host, status, found_by) VALUES (%s, %s, 'approved', 'ai')", (other, SHARED))
    page_id = _on_the_page(world)
    rows = q(world.conn, "SELECT host, evidence_url, start_pages, also_used_by, answer FROM control.waiting_hosts "
                         "WHERE brand_id = %s", (page_id,))
    assert rows == ((SHARED, "https://seen.test/here", 1, "Zz Parent Co", None),)
    _answer(world, SHARED, "near")
    assert q(world.conn, "SELECT answer FROM control.waiting_hosts WHERE brand_id = %s", (page_id,)) == (("near",),)
    _sync(world)
    assert q(world.conn, "SELECT 1 FROM control.waiting_hosts WHERE brand_id = %s", (page_id,)) == ()


@pytest.mark.parametrize("answer, domain, decision", [
    ("all", ("approved", "all"), ("confirmed", "user")), ("near", ("approved", "near"), ("confirmed", "user")),
    ("no", ("stopped", "all"), ("rejected", "user"))])
def test_an_answer_is_taken_once_at_the_next_run_s_start(world, answer, domain, decision):
    _waits(world, SHARED)
    _answer(world, SHARED, answer)
    _sync(world)
    assert _domain(world, SHARED) == domain and _decision(world, SHARED) == decision
    q(world.conn, "UPDATE brand_domains SET status = 'stopped' WHERE brand_id = %s AND host = %s", (world.brand_id, SHARED))
    _sync(world)  # `./crawl stop` afterwards is not undone by the old answer
    assert _domain(world, SHARED)[0] == "stopped"


def test_the_last_answer_counts(world):
    _waits(world, SHARED)
    _answer(world, SHARED, "no")
    _answer(world, SHARED, "all")
    _sync(world)
    assert _domain(world, SHARED) == ("approved", "all")


def test_the_admin_page_may_answer_and_nothing_more(admin_conn):
    with admin_conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM control.waiting_hosts")
        cur.execute("SELECT COUNT(*) FROM control.host_answers")
    assert refused(admin_conn, "UPDATE control.host_answers SET taken_at = now()")
    assert refused(admin_conn, "DELETE FROM control.host_answers")


def test_a_run_says_how_many_sites_wait(world):
    from crawler.auto import _waiting_sites
    before = q(world.conn, "SELECT COUNT(*) FROM control.waiting_hosts WHERE start_pages > 0 AND answer IS NULL")[0][0]
    _on_the_page(world)
    _waits(world, SHARED)
    start(world, "/brand", host=SHARED)
    summary = {"needs_you": []}
    _waiting_sites(world.conn, summary)
    assert summary["needs_you"] == [f"{before + 1} website(s) the crawler found wait for your answer: admin page, Hosts tab"]


# ---------------------------------------------------------------- near: another company's site

def _shared_site(world):
    """/brand is the start; it links a page of a product and one of the parent's; each links on."""
    serve(world, "/brand", "/valve-9", "/about-us", host=SHARED)
    serve(world, "/valve-9", "/valve-9.pdf", "/pumps", host=SHARED)
    serve_pdf(world, "/valve-9.pdf", host=SHARED)
    serve(world, "/about-us", "/careers", host=SHARED)
    serve(world, "/pumps", "/pump-1.pdf", host=SHARED)
    serve(world, "/careers", host=SHARED)
    serve_pdf(world, "/pump-1.pdf", host=SHARED)
    start(world, "/brand", host=SHARED)
    _waits(world, SHARED)


def test_near_reads_the_start_page_what_it_links_to_and_their_pdfs(world):
    _shared_site(world)
    _answer(world, SHARED, "near")
    _sync(world)
    crawl(world)
    assert set(paths(world)) == {"/brand", "/valve-9", "/about-us", "/valve-9.pdf"}
    world.clock.advance(40 * 86400)  # not on a later turn either
    crawl(world)
    assert set(paths(world)) == {"/brand", "/valve-9", "/about-us", "/valve-9.pdf"}


def test_all_reads_the_whole_site(world):  # guard
    _shared_site(world)
    _answer(world, SHARED, "all")
    _sync(world)
    crawl(world)
    assert {"/pumps", "/careers", "/pump-1.pdf"} <= set(paths(world))


def test_near_also_follows_pages_that_name_the_brand(world):
    _renamed(world, "Zorbexline")
    _shared_site(world)
    serve(world, "/valve-9", "/valve-9.pdf", "/pumps", "/brands/zorbexline/heads", host=SHARED)
    serve(world, "/brands/zorbexline/heads", "/heads.pdf", "/careers", host=SHARED)
    serve_pdf(world, "/heads.pdf", host=SHARED)
    _answer(world, SHARED, "near")
    _sync(world)
    crawl(world)
    assert "/heads.pdf" in paths(world)
    assert "/pumps" not in paths(world)


def test_near_does_not_read_the_other_company_s_sitemap(world):
    from crawler.sitemaps import read_sitemaps
    start(world, "/brand/start", host=SHARED)
    serve(world, "/brand/start", host=SHARED)
    listed = f"<urlset><url><loc>{world.url(SHARED, '/brand/other')}</loc></url></urlset>".encode()
    world.site.route("/robots.txt", f"Sitemap: {world.url(SHARED, '/s.xml')}".encode(), host=SHARED)
    world.site.route("/s.xml", listed, headers={"Content-Type": "application/xml"}, host=SHARED)
    _waits(world, SHARED)
    _answer(world, SHARED, "near")
    _sync(world)
    crawl(world)
    assert read_sitemaps(world.conn, world.fetcher(), world.brand) == 0
