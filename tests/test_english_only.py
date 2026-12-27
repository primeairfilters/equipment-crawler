"""The crawler takes only English (user, 2026-12-27: "I only want English for what ever the crawler gets across everything
not just manuals"). What the library had before stays. The 2026-10-28 rule covered scanned pages only, so 2,684 Spanish
documents and about 13,000 in other languages came in.

Measured on prod: 15 of 6,000 English documents are taken for another language, and 885 of 1,200 others are caught; the
rest are caught by the AI's language tag. A PDF's address says nothing: 189 of 239 under /es/ are English."""
import pytest

from fakeai import FakeAI
from p11support import PDF, crawl, paths, serve, start, state, world  # noqa: F401
from p3support import make_page, make_pdf, new_brand, q, settle
from test_p11b_tagging import tags
from test_work_list import DAY

SPANISH = ["Lea las instrucciones antes de instalar la unidad en el lugar.", "La unidad debe estar conectada a tierra por un",
           "electricista y no se debe usar con el cable dañado.", "Desconecte la unidad antes de limpiar los filtros para",
           "que no se dañe el motor. Modelo RA15AZ24AJ3CA"]
ENGLISH = ["Read the instructions before you install the unit.", "The unit must be grounded by an electrician and should",
           "not be used with a damaged cord. Disconnect the unit", "before cleaning the filters so that the motor is not",
           "damaged. Model RA15AZ24AJ3CA"]
NUMBERS = ["RA15AZ24AJ3CA 24000 BTU 208/230 V 60 Hz", "RA15AZ36AJ3CA 36000 BTU 208/230 V 60 Hz"] * 12


def test_the_language_of_a_text():
    from crawler.language import not_english
    es, en, num = "\n".join(SPANISH), "\n".join(ENGLISH), "\n".join(NUMBERS)
    assert not_english([es]) == "es" and not_english([es, num]) == "es"
    assert not_english([en]) is None and not_english([es, en]) is None  # a manual with an English half is kept
    assert not_english([num]) is None and not_english([]) is None and not_english(["", "RA15"]) is None  # not clear: kept
    assert not_english(["Перед установкой прочитайте инструкцию и отключите питание устройства от сети полностью"]) == "script"


@pytest.mark.parametrize("url", [
    "https://www.robertshaw.com/de/parts/10-600-series/", "https://a.test/es/aplicaciones/x", "https://a.test/fr-ca/produits",
    "https://a.test/ch/de/produkte", "https://a.test/cs-cz/produkty", "https://a.test/pt_br/x", "https://es.a.test/productos"])
def test_a_web_page_in_another_language_s_section_is_skipped(url):
    from crawler.rules import decide
    decision = decide(url, "Products", keywords=[])
    assert decision.verdict == "skip" and "not English" in decision.reason


@pytest.mark.parametrize("url", [
    "https://a.test/es/docs/manual.pdf", "https://a.test/es/?wpdmdl=12", "https://a.test/es/download/123",
    "https://a.test/en/products/x", "https://a.test/en-us/products/x", "https://a.test/ch/en/products", "https://a.test/au/en/x",
    "https://a.test/products/de/x", "https://a.test/no-frost/x", "https://a.test/id/12", "https://a.test/uk/products",
    "https://a.test/de", "https://desk.a.test/products",
    # prod 2026-12-27: Siemens's support site is under /cs/ (not Czech), and a country's folder before the English one
    "https://support.industry.siemens.com/cs/products/6es7", "https://www.mieleusa.com/cs/about-miele/sustainability-92",
    "https://ph.parker.com/it/en/series/refrigerant-controllers", "https://www.eaton.com/ro/en-gb/catalog/backup-power",
    "https://pro.fluidra.com/bg_en/catalog/category/view", "https://www.lennox.com/dA/cc158ce8e9999425a881/Elite"])
def test_other_addresses_are_not_judged_by_language(url):
    from crawler.rules import decide
    assert "not English" not in (decide(url, "Products", keywords=[]).reason or "")


def pdf_on_the_site(world, lines):
    start(world)
    serve(world, "/start", "/manual.pdf")
    world.site.route("/manual.pdf", make_pdf([lines]), headers=PDF)


def stored(world):
    return world.one("SELECT COUNT(*) FROM document_urls u JOIN pages p ON p.id = u.page_id WHERE p.brand_id = %s",
                     (world.brand_id,))[0][0]


def test_a_pdf_in_another_language_is_not_taken_nor_asked_for_again(world):
    pdf_on_the_site(world, SPANISH)
    crawl(world)
    assert stored(world) == 0
    row = world.one("SELECT extraction_status, decision, decision_reason FROM pages WHERE brand_id = %s AND is_pdf",
                    (world.brand_id,))[0]
    assert row == ("skipped", "skip", "not English (es)")
    assert world.one("SELECT COUNT(*) FROM page_text t JOIN pages p ON p.id = t.page_id WHERE p.brand_id = %s AND p.is_pdf "
                     "AND t.body <> ''", (world.brand_id,))[0][0] == 0
    world.clock.advance(40 * DAY)
    crawl(world)
    assert paths(world).count("/start") == 2 and paths(world).count("/manual.pdf") == 1


def test_an_english_pdf_is_taken(world):  # guard
    pdf_on_the_site(world, ENGLISH)
    crawl(world)
    assert stored(world) == 1


def test_a_pdf_the_library_already_has_stays(world):
    import crawler.language
    pdf_on_the_site(world, SPANISH)
    real, crawler.language.not_english = crawler.language.not_english, lambda texts: None  # taken before the rule
    try:
        crawl(world)
    finally:
        crawler.language.not_english = real
    assert stored(world) == 1
    world.clock.advance(40 * DAY)
    crawl(world)
    assert stored(world) == 1 and paths(world).count("/manual.pdf") == 2
    assert world.one("SELECT decision FROM pages WHERE brand_id = %s AND is_pdf", (world.brand_id,))[0][0] == "crawl"


def test_a_sitemap_s_pages_in_another_language_are_not_added(world):
    from crawler.sitemaps import read_sitemaps
    start(world, "/shop/start")
    start(world, "/de/start")
    world.site.route("/robots.txt", f"Sitemap: {world.url('ruud.test', '/s.xml')}".encode())
    urls = "".join(f"<url><loc>{world.url('ruud.test', p)}</loc></url>" for p in ("/shop/a", "/de/a"))
    world.site.route("/s.xml", f"<urlset>{urls}</urlset>".encode(), headers={"Content-Type": "application/xml"})
    serve(world, "/shop/start")
    crawl(world)
    read_sitemaps(world.conn, world.fetcher(), world.brand)
    added = [r[0] for r in world.one("SELECT url FROM start_urls WHERE brand_id = %s AND found_by = 'sitemap'", (world.brand_id,))]
    assert added == [world.url("ruud.test", "/shop/a")]


def waiting(conn, pages, url=None):
    name, brand_id = new_brand(conn)
    return name, make_page(conn, brand_id, make_pdf(pages), is_pdf=True, **({"url": url} if url else {}))


def hidden(conn, page_id):
    rows = q(conn, "SELECT d.hidden_reason FROM documents d JOIN document_urls u ON u.document_id = d.id WHERE u.page_id = %s",
             (page_id,))
    return rows[0][0] if rows else None


def test_a_waiting_document_in_another_language_is_never_paid_for(runtime_conn):
    name, page_id = waiting(runtime_conn, [SPANISH])
    fake = FakeAI(lambda r: tags(language="es"))
    settle(runtime_conn, fake, name)
    assert fake.requests == []
    assert q(runtime_conn, "SELECT extraction_status FROM pages WHERE id = %s", (page_id,))[0][0] == "skipped"
    settle(runtime_conn, fake, name)
    assert fake.requests == []


def test_a_document_the_ai_finds_to_be_in_another_language_is_hidden(runtime_conn):
    name, page_id = waiting(runtime_conn, [NUMBERS])
    settle(runtime_conn, FakeAI(lambda r: tags(language="de")), name)
    assert hidden(runtime_conn, page_id) == "not English (de)"


def test_a_document_with_an_english_page_is_not_hidden(runtime_conn):  # guard
    name, page_id = waiting(runtime_conn, [SPANISH, ENGLISH])
    settle(runtime_conn, FakeAI(lambda r: tags(language="es")), name)
    assert hidden(runtime_conn, page_id) is None
    assert q(runtime_conn, "SELECT count(*) FROM document_urls WHERE page_id = %s", (page_id,))[0][0] == 1
