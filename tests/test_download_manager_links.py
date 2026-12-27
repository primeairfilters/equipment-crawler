"""WordPress Download Manager links (?wpdmdl=NNNN) are PDFs without saying so.

Prod 2026-12-27: all 576 fetched ones (American Standard, Viking Spas, Kolpak, Polar King) were PDFs. Blue-White's 21
like it ("A1A Instruction Manual") sat waiting for the AI link check, and its site allows about one request an hour, so
its manuals must also come before its web pages."""
import pytest

from p11support import crawl, page, paths, serve, start, state, world  # noqa: F401


@pytest.mark.parametrize("url", [
    "https://www.blue-white.com/?wpdmdl=46439",
    "https://vikingspas.com/download/panel-manual/?wpdmdl=1145&masterkey=wJbe",
    "https://a.test/download/x/?ref=1&wpdmdl=385&refresh=6b2435fd"])
def test_a_download_manager_link_is_a_pdf(url):
    from crawler.rules import decide, is_pdf_link
    assert is_pdf_link(url)
    assert decide(url, "", keywords=[]).verdict == "crawl"


@pytest.mark.parametrize("url", ["https://a.test/?wpdmdl=", "https://a.test/?wpdmdl=abc", "https://a.test/?xwpdmdl=12",
                                 "https://a.test/wpdmdl=12", "https://a.test/?q=wpdmdl", "https://a.test/?s=wpdmdl=12"])
def test_other_addresses_are_not(url):  # guard
    from crawler.rules import is_pdf_link
    assert not is_pdf_link(url)


def test_it_is_fetched_first_without_asking_the_ai_and_one_step_past_the_limit(world):
    from p3support import make_pdf
    start(world, depth=0)
    serve(world, "/start", "/page", "/?wpdmdl=46439")
    serve(world, "/page")
    world.site.route("/", make_pdf([["F-1000 Instruction Manual"]]), headers={"Content-Type": "application/pdf"})
    crawl(world, checker=None)
    assert state(world, "/?wpdmdl=46439")[0] == "fetched"


def test_one_left_past_the_limit_is_taken_by_a_later_turn(world):
    from p3support import make_pdf
    from test_work_list import _row
    sid = start(world)
    serve(world, "/start")
    world.site.route("/", make_pdf([["F-1000 Instruction Manual"]]), headers={"Content-Type": "application/pdf"})
    _row(world, "/?wpdmdl=46439", fetch_state="beyond_depth", start_url_id=sid, depth=4)
    crawl(world, checker=None)
    assert state(world, "/?wpdmdl=46439")[0] == "fetched"
