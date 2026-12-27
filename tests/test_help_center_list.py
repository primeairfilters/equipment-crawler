"""A help center's own list says which articles were edited since they were read, 100 a request. Prod 2026-12-27: 2,698 read
article pages on support.trane.com, each asked for again every 30 days, 10 seconds apart: about 7.5 hours a month."""
import json
from datetime import timedelta

from p11support import crawl, paths, serve, start, world  # noqa: F401
from test_work_list import DAY

JSON = {"Content-Type": "application/json; charset=utf-8"}
LIST = "/api/v2/help_center/en-us/articles.json"


def one(n):
    return f"/api/v2/help_center/en-us/articles/{n}.json"


def center(world, numbers, edited=None, status=200, pages=1):
    """Serves the articles one by one and the list; edited: {number: days after the clock's now}."""
    for n in numbers:
        body = json.dumps({"article": {"id": n, "title": f"Article {n}", "body": f"<p>How to wire unit {n}.</p>"}})
        world.site.route(one(n), body.encode(), headers=JSON)
    long_ago = world.clock.now() - timedelta(days=400)
    listed = [{"id": n, "edited_at": ((world.clock.now() + timedelta(days=edited[n])) if n in (edited or {}) else long_ago)
               .strftime("%Y-%m-%dT%H:%M:%SZ")} for n in numbers]
    for page in range(1, pages + 1):
        world.site.route(f"{LIST}?per_page=100&page={page}", json.dumps(
            {"page": page, "page_count": pages, "articles": listed[page - 1::pages]}).encode(), headers=JSON, status=status)


def site(world, count=6, **kw):
    numbers = list(range(1001, 1001 + count))
    start(world)
    serve(world, "/start", *[f"/hc/en-us/articles/{n}-Wiring" for n in numbers])
    center(world, numbers, **kw)
    crawl(world)
    assert sum(paths(world).count(one(n)) for n in numbers) == count and not any(LIST in p for p in paths(world))
    return numbers


def again(world, numbers, days=31):
    before = len(paths(world))
    world.clock.advance(days * DAY)
    crawl(world)
    return paths(world)[before:]


def test_only_the_edited_articles_are_asked_for_again(world):
    numbers = site(world, edited={1003: 5})
    asked = again(world, numbers)
    assert [p for p in asked if LIST in p] == [f"{LIST}?per_page=100&page=1"]
    assert [n for n in numbers if one(n) in asked] == [1003]
    assert not [p for p in again(world, numbers, days=2) if "/help_center/" in p]  # nothing is due for another 30 days


def test_an_article_no_longer_listed_is_asked_for(world):
    numbers = site(world)
    center(world, numbers[:-1])
    asked = again(world, numbers)
    assert [n for n in numbers if one(n) in asked] == [numbers[-1]]


def test_every_page_of_the_list_is_read(world):
    numbers = site(world, count=8, pages=3)
    asked = again(world, numbers)
    assert sum(LIST in p for p in asked) == 3 and not [n for n in numbers if one(n) in asked]


def test_a_few_articles_are_asked_for_one_by_one(world):
    numbers = site(world, count=3)
    asked = again(world, numbers)
    assert not any(LIST in p for p in asked) and all(one(n) in asked for n in numbers)


def test_a_list_longer_than_the_articles_that_are_due_is_left_after_its_first_page(world):
    numbers = site(world, count=6, pages=9)
    asked = again(world, numbers)
    assert sum(LIST in p for p in asked) == 1 and all(one(n) in asked for n in numbers if n != numbers[0])


def test_a_help_center_that_refuses_its_list_is_read_as_before(world):
    numbers = site(world, status=403)
    asked = again(world, numbers)
    assert all(one(n) in asked for n in numbers)
