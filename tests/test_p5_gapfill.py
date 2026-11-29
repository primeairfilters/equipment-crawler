"""P5: gap-fill (decision D15): a targeted web search for ENERGY STAR models that still have no specs.

gap_fill(conn, client, *, brand=None, now=None, cap_usd=None, max_searches=MAX_SEARCHES_PER_MONTH) never commits.
Decided by D15 and tested here:
- the worklist comes only from ENERGY STAR models (energy_star_confirmed) of a TRACKED brand that have no specs;
- one search per model family (family = the first 6 characters of the model key), not per model;
- a free check first: if text we already stored mentions the family, no paid search is made for it;
- at most 2,000 searches a month, counted from ai_calls (purpose 'gapfill', column searches);
- a search that found nothing is not repeated for 6 months, one that found documents not for 30 days;
- the search is limited to the brand's approved hosts, one search per call (max_uses 1);
- the search text holds the brand name and the family only, never full model numbers.
The client is a fake with find_documents(model, brand, query, hosts, max_uses, max_tokens), see FakeGapAI.

Every family used here is made up per test (see fam), because the free check looks at ALL stored page text and
the testing database may hold text left over from other runs.
"""
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from fakeai import FakeGapAI
from p3support import make_doc, new_brand, q

T0 = datetime(2031, 5, 10, 9, 0)
HAIKU, SONNET = "claude-haiku-5-5", "claude-sonnet-5-5"


def fam(prefix="Q"):
    """A 6-character family that appears nowhere else: a letter prefix plus random hex."""
    return (prefix + uuid.uuid4().hex.upper())[:6]


def model(family, tail="24XYZ"):
    return family + tail


def tracked(conn, models, host="ruud.test"):
    """A tracked brand with an approved host and ENERGY STAR models that have no specs."""
    from crawler.brands import approve_host
    name, brand_id = new_brand(conn)
    if host:
        approve_host(conn, host, brand=name)
    add_es_models(conn, name, models)
    return name, brand_id


def add_es_models(conn, manufacturer_name, models):
    from crawler.store import alias_key
    with conn.cursor() as cur:
        cur.execute("INSERT INTO manufacturers (name, name_key) VALUES (%s, %s) "
                    "ON CONFLICT (name_key) DO UPDATE SET name_key = EXCLUDED.name_key RETURNING id",
                    (manufacturer_name, alias_key(manufacturer_name)))
        mid = cur.fetchone()[0]
        for m in models:
            cur.execute("INSERT INTO models (manufacturer_id, model_number, model_key, energy_star_confirmed) "
                        "VALUES (%s, %s, %s, true) ON CONFLICT (manufacturer_id, model_key) DO UPDATE SET energy_star_confirmed = true",
                        (mid, m, m))


def run(conn, fake, name, **kw):
    from crawler.gapfill import gap_fill
    kw.setdefault("now", T0)
    return gap_fill(conn, fake, brand=name, **kw)


# ---------------------------------------------------------------- families

@pytest.mark.parametrize("key,family", [("RA15AZ24AJ3CA", "RA15AZ"), ("RD18AY36AJVCA", "RD18AY"),
                                         ("EL16XP1048230A01", "EL16XP"), ("48FCEM08A2A60A0A0", "48FCEM"), ("ABC12", "ABC12")])
def test_family_is_the_first_six_characters(key, family):
    from crawler.gapfill import family as family_of
    assert family_of(key) == family


def test_the_limit_is_2000_searches_a_month():
    # 2026-11-21: 200 searches cost $2.29 in November; at 200 the 16,335 ENERGY STAR models with no document, and the
    # models found only in spec sheets, would take years.
    from crawler.gapfill import MAX_SEARCHES_PER_MONTH
    assert MAX_SEARCHES_PER_MONTH == 2000


# ---------------------------------------------------------------- models found in documents, with no manual

def found_in_docs(conn, name, key, doc_type, trade=None, title=None):
    """A model the crawler found in one of its documents (not ENERGY STAR), and that document's page text."""
    from p3support import linked_doc
    document_id = linked_doc(conn, name, key, doc_type)
    if title:
        with conn.cursor() as cur:
            cur.execute("UPDATE documents SET title = %s WHERE id = %s", (title, document_id))
    if trade:
        with conn.cursor() as cur:
            cur.execute("UPDATE models SET trade = %s WHERE model_key = %s", (trade, key))


def test_a_model_found_only_in_a_spec_sheet_is_searched_for_its_manual(runtime_conn):
    f = fam("S")
    name, brand_id = tracked(runtime_conn, [])
    found_in_docs(runtime_conn, name, model(f), "spec_sheet")
    make_doc(runtime_conn, brand_id, [f"Spec sheet for {model(f)}"])  # the text it was found in: no free skip for it
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert len(fake.searches()) == 1
    query = fake.searches()[0][3]
    assert f in query and "manual" in query and "spec sheet" not in query


def test_a_model_with_an_install_or_service_manual_is_not_searched(runtime_conn):
    a, b = fam("I"), fam("V")
    name, brand_id = tracked(runtime_conn, [])
    found_in_docs(runtime_conn, name, model(a), "install_manual")
    found_in_docs(runtime_conn, name, model(b), "service_manual")
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert fake.searches() == []


@pytest.mark.parametrize("title", ["Owner's Manual Split Air Conditioner", "Use & Care Guide - Electronic Dryer",
                                   "Gas Range Use and Care Manual", "Owners Manual", "Floor Console Ductless System Owner’s Manual",
                                   "WINDOW TYPE ROOM AIR CONDITIONER User's Manual", "Homeowners Manual Ecomatic HS 3220"])
def test_an_owner_only_manual_does_not_count_as_the_models_manual(runtime_conn, title):
    # LIVE_CAMERA_CIRCLE D15 (the user, 2026-11-22): prod had 999 owner's manuals tagged install or service manual, so
    # 574 families counted as having a manual and the tech's install manual was never searched for.
    f = fam("W")
    name, brand_id = tracked(runtime_conn, [])
    found_in_docs(runtime_conn, name, model(f), "install_manual", title=title)
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert [f in s[3] for s in fake.searches()] == [True]


@pytest.mark.parametrize("title", ["Owner's Manual & Installation Instructions", "RANGE HOOD Installation, Use and Care Manual",
                                   "Premium Control Installation and User Guide",
                                   "MEW1 Series Owner's Manual Installation, Operation, & Maintenance Instructions",
                                   "Split System Installation Manual"])
def test_a_manual_that_is_also_for_the_installer_still_counts(runtime_conn, title):
    f = fam("C")
    name, brand_id = tracked(runtime_conn, [])
    found_in_docs(runtime_conn, name, model(f), "install_manual", title=title)
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert fake.searches() == []


def _types(conn, key, model_type=None, doc_type_of_equipment=None):
    """The model's own equipment_type, and that of every document linked to it."""
    with conn.cursor() as cur:
        cur.execute("UPDATE models SET equipment_type = %s WHERE model_key = %s", (model_type, key))
        cur.execute("UPDATE documents SET equipment_type = %s WHERE id IN (SELECT document_id FROM document_models "
                    "WHERE model_key = %s)", (doc_type_of_equipment, key))


@pytest.mark.parametrize("manual_type", ["accessory", "thermostat_control"])
@pytest.mark.parametrize("model_type", ["furnace", None])
def test_an_accessory_or_thermostat_manual_does_not_count_as_a_units_manual(runtime_conn, manual_type, model_type):
    # 2026-11-29 (the user: option A): prod's Daikin DM80VC furnace counted as "has a manual" only through the Daikin
    # One+ thermostat guide and a masonry vent kit sheet, so its own install manual was never searched for. 340 models
    # (214 families) were covered only that way. A model with no type (most ENERGY STAR rows) is a unit too.
    f = fam("X")
    name, brand_id = tracked(runtime_conn, [])
    found_in_docs(runtime_conn, name, model(f), "install_manual", title="Smart Thermostat Reference Guide")
    _types(runtime_conn, model(f), model_type, manual_type)
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert [f in s[3] for s in fake.searches()] == [True]


def test_an_energy_star_unit_covered_only_by_a_thermostat_manual_is_searched_for_its_manual(runtime_conn):
    from crawler.gapfill import WANT_MANUAL
    from p3support import linked_doc
    f = fam("E")
    name, brand_id = tracked(runtime_conn, [model(f)])
    linked_doc(runtime_conn, name, model(f), "install_manual")
    _types(runtime_conn, model(f), None, "thermostat_control")
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert [s[3] for s in fake.searches()] == [f"{name} {f} {WANT_MANUAL}"]


@pytest.mark.parametrize("model_type,manual_type", [("accessory", "accessory"), ("thermostat_control", "thermostat_control"),
                                                    ("accessory", "thermostat_control"), ("furnace", "furnace"),
                                                    ("furnace", None), (None, None)])
def test_a_manual_still_counts_for_its_own_kind_of_model(runtime_conn, model_type, manual_type):
    f = fam("K")
    name, brand_id = tracked(runtime_conn, [])
    found_in_docs(runtime_conn, name, model(f), "install_manual")
    _types(runtime_conn, model(f), model_type, manual_type)
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert fake.searches() == []


def test_a_unit_with_its_own_manual_and_a_thermostat_guide_is_not_searched(runtime_conn):
    from p3support import linked_doc
    f = fam("B")
    name, brand_id = tracked(runtime_conn, [])
    found_in_docs(runtime_conn, name, model(f), "install_manual")
    _types(runtime_conn, model(f), "furnace", "furnace")
    guide = linked_doc(runtime_conn, name, model(f), "install_manual")
    with runtime_conn.cursor() as cur:
        cur.execute("UPDATE documents SET equipment_type = 'thermostat_control' WHERE id = %s", (guide,))
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert fake.searches() == []


def test_the_missing_manual_search_also_asks_for_the_owners_manual(runtime_conn):
    # D15: Tech Support users need the owner's ("Use & Care") manual most.
    f = fam("U")
    name, brand_id = tracked(runtime_conn, [])
    found_in_docs(runtime_conn, name, model(f), "spec_sheet")
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    query = fake.searches()[0][3].lower()
    assert "installation manual" in query and "service manual" in query
    assert "owner's manual" in query and "use and care" in query


def test_a_found_model_outside_the_brands_trades_is_not_searched(runtime_conn):
    keep, other = fam("K"), fam("O")
    name, brand_id = tracked(runtime_conn, [])
    with runtime_conn.cursor() as cur:
        cur.execute("UPDATE brands SET trades = ARRAY['hvac'] WHERE id = %s", (brand_id,))
    found_in_docs(runtime_conn, name, model(keep), "brochure", trade="hvac")
    found_in_docs(runtime_conn, name, model(other), "brochure", trade="plumbing")
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert [keep in s[3] for s in fake.searches()] == [True]


# 2026-11-29: an ENERGY STAR model counted as covered by any document, and the found-model search skipped ENERGY STAR
# models, so one with only a spec sheet or brochure was never searched for its manual (prod: 81 of 900 sampled).

def es_listed(conn, brand_id, family_name, category):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO public_models (brand_id, source, list_id, brand_name, model_number, model_key, family, "
                    "category) VALUES (%s, 'energystar_index', %s, 'x', %s, %s, %s, %s)",
                    (brand_id, uuid.uuid4().hex, model(family_name), model(family_name), family_name, category))


def test_an_energy_star_model_with_only_a_spec_sheet_is_searched_for_its_manual(runtime_conn):
    f = fam("E")
    name, brand_id = tracked(runtime_conn, [model(f)])
    found_in_docs(runtime_conn, name, model(f), "spec_sheet")  # the ENERGY STAR model's own row
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert len(fake.searches()) == 1
    query = fake.searches()[0][3]
    assert f in query and "manual" in query and "spec sheet" not in query


def test_an_energy_star_model_with_its_manual_is_not_searched(runtime_conn):
    f = fam("E")
    name, brand_id = tracked(runtime_conn, [model(f)])
    found_in_docs(runtime_conn, name, model(f), "install_manual")
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert fake.searches() == []


def test_an_energy_star_model_with_only_a_spec_sheet_is_kept_to_the_brands_trades_by_its_listed_category(runtime_conn):
    """ENERGY STAR rows mostly have no trade of their own (prod: 16,261 of 17,171), so their listed category decides."""
    hvac, washer = fam("H"), fam("W")
    name, brand_id = tracked(runtime_conn, [model(hvac), model(washer)])
    with runtime_conn.cursor() as cur:
        cur.execute("UPDATE brands SET trades = ARRAY['hvac'] WHERE id = %s", (brand_id,))
    es_listed(runtime_conn, brand_id, hvac, "Central Air Conditioners and Air Source Heat Pumps")
    es_listed(runtime_conn, brand_id, washer, "Clothes Washers")
    found_in_docs(runtime_conn, name, model(hvac), "spec_sheet")
    found_in_docs(runtime_conn, name, model(washer), "spec_sheet")
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert [hvac in s[3] for s in fake.searches()] == [True]


# ---------------------------------------------------------------- what is searched, and how

def test_one_search_per_family_limited_to_the_brands_approved_hosts(runtime_conn):
    a, b = fam("A"), fam("B")
    models = [model(a, "24AJ3CA"), model(a, "30AJ3CA"), model(a, "36AJ3CA"), model(b, "36AJVCA")]
    name, brand_id = tracked(runtime_conn, models)
    from crawler.brands import approve_host
    approve_host(runtime_conn, "files.myrheem.com", brand=name)
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    searches = fake.searches()
    assert len(searches) == 2
    queries = [s[3] for s in searches]
    assert sum(a in qu for qu in queries) == 1 and sum(b in qu for qu in queries) == 1
    for _, used_model, brand, query, hosts, max_uses, max_tokens in searches:
        assert used_model == HAIKU and brand == name and name in query
        assert hosts == ("files.myrheem.com", "ruud.test")
        assert max_uses == 1 and isinstance(max_tokens, int) and max_tokens > 0
        assert not any(full in query for full in models)


def test_sonnet_is_used_when_haiku_cannot_search_the_web(runtime_conn):
    name, brand_id = tracked(runtime_conn, [model(fam())])
    fake = FakeGapAI(web_search_models=(SONNET,))
    run(runtime_conn, fake, name)
    assert [s[1] for s in fake.searches()] == [SONNET]


def test_models_that_already_have_a_document_get_no_document_search_only_the_manual_one(runtime_conn):
    from crawler.gapfill import WANT_ANY, WANT_MANUAL
    from p3support import linked_doc
    done, todo = fam("D"), fam("T")
    name, brand_id = tracked(runtime_conn, [model(done), model(todo)])
    linked_doc(runtime_conn, name, model(done))  # a spec sheet: since 2026-11-29 its manual is searched for
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    queries = [s[3] for s in fake.searches()]
    assert [q_ for q_ in queries if q_.endswith(WANT_ANY)] == [f"{name} {todo} {WANT_ANY}"]
    assert [q_ for q_ in queries if q_.endswith(WANT_MANUAL)] == [f"{name} {done} {WANT_MANUAL}"]


def test_a_brand_with_no_approved_host_is_not_searched(runtime_conn):
    name, brand_id = tracked(runtime_conn, [model(fam())], host=None)
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert fake.searches() == []


def test_energy_star_models_of_a_brand_we_do_not_track_are_never_searched(runtime_conn):
    mine, theirs = fam("M"), fam("O")
    name, brand_id = tracked(runtime_conn, [model(mine)])
    other = "Zz" + uuid.uuid4().hex[:10]  # a manufacturer that is not one of our brands
    add_es_models(runtime_conn, other, [model(theirs)])
    fake = FakeGapAI()
    from crawler.gapfill import gap_fill
    gap_fill(runtime_conn, fake, now=T0)  # no brand given: every tracked brand
    assert all(theirs not in s[3] for s in fake.searches())
    assert any(mine in s[3] for s in fake.searches())  # control: the tracked brand's family was searched


def test_a_found_document_on_an_approved_host_becomes_a_start_url_and_ahri_never_does(runtime_conn):
    name, brand_id = tracked(runtime_conn, [model(fam())])
    docs = {"documents": [
        {"url": "https://ruud.test/docs/ra15az-spec.pdf", "evidence_url": "https://ruud.test/ra15az"},
        {"url": "https://www.ahridirectory.org/x", "evidence_url": "https://www.ahridirectory.org/x"},
    ]}
    run(runtime_conn, FakeGapAI(docs), name)
    rows = q(runtime_conn, "SELECT url, found_by FROM start_urls WHERE brand_id = %s", (brand_id,))
    assert rows == (("https://ruud.test/docs/ra15az-spec.pdf", "gapfill"),)  # labelled for what found it (P20; was "discover")


def test_the_search_is_logged_with_its_one_search_and_cost(runtime_conn):
    name, brand_id = tracked(runtime_conn, [model(fam())])
    run(runtime_conn, FakeGapAI(input_tokens=2000, output_tokens=300, searches=1), name)
    rows = q(runtime_conn, "SELECT purpose, model, input_tokens, output_tokens, searches, is_batch, rejected, cost_usd "
                           "FROM ai_calls WHERE brand_id = %s", (brand_id,))
    assert len(rows) == 1
    purpose, used_model, tin, tout, searches, is_batch, rejected, cost = rows[0]
    assert (purpose, used_model, tin, tout, searches, is_batch, rejected) == ("gapfill", HAIKU, 2000, 300, 1, 0, 0)
    assert Decimal(str(cost)) == Decimal("0.01035")  # 2000 in + 300 out at Haiku prices + one $0.01 search


# ---------------------------------------------------------------- the free check comes first

def test_the_free_check_runs_before_any_paid_search(runtime_conn):
    held, open_ = fam("AA"), fam("ZZ")  # held sorts first, so a search-first order would spend the only search on it
    name, brand_id = tracked(runtime_conn, [model(held), model(open_)])
    other_name, other_id = new_brand(runtime_conn)
    spaced = " ".join([model(held)[:3], model(held)[3:]])  # stray space inside the model, as PDF text often has
    make_doc(runtime_conn, other_id, [f"Model {spaced}\nSEER2 15.2"])  # text we already hold, even under another brand
    fake = FakeGapAI()
    run(runtime_conn, fake, name, max_searches=1)
    searches = fake.searches()
    assert len(searches) == 1
    assert open_ in searches[0][3] and held not in searches[0][3]


def test_a_family_we_already_hold_text_for_is_not_searched_at_all(runtime_conn):
    held = fam("H")
    name, brand_id = tracked(runtime_conn, [model(held)])
    other_name, other_id = new_brand(runtime_conn)
    make_doc(runtime_conn, other_id, [f"Model {model(held)}\nSEER2 15.2"])
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    assert fake.searches() == []
    assert q(runtime_conn, "SELECT COUNT(*) FROM ai_calls WHERE brand_id = %s", (brand_id,))[0][0] == 0


# 2026-11-29: the free check reads all of page_text (1.3 GB on prod, no index; one check for a family that is not there
# passed the read-only login's 10 s). It ran before the money check, so a brand's turn with no money left still paid
# for one, and a family whose text we hold was checked again on every turn.

def _counted_text_check(monkeypatch, answer):
    import crawler.gapfill
    checks = []

    def holds(conn, fam_):
        checks.append(fam_)
        return answer

    monkeypatch.setattr(crawler.gapfill, "_holds_text", holds)
    return checks


def test_with_no_money_left_the_free_check_is_not_run(runtime_conn, monkeypatch):
    name, brand_id = tracked(runtime_conn, [model(fam())])
    checks = _counted_text_check(monkeypatch, False)
    fake = FakeGapAI()
    run(runtime_conn, fake, name, cap_usd=Decimal("0.005"))
    assert checks == [] and fake.searches() == []
    run(runtime_conn, fake, name, cap_usd=Decimal("25"))  # control: with money, checked and then searched
    assert len(checks) == 1 and len(fake.searches()) == 1


def test_a_family_whose_text_we_hold_is_checked_again_only_after_a_while(runtime_conn, monkeypatch):
    from crawler.gapfill import HELD_RECHECK
    f = fam("R")
    name, brand_id = tracked(runtime_conn, [model(f)])
    checks = _counted_text_check(monkeypatch, True)
    fake = FakeGapAI()
    run(runtime_conn, fake, name)
    run(runtime_conn, fake, name, now=T0 + timedelta(days=1))
    assert checks == [f] and fake.searches() == []  # the second turn trusted the first answer
    run(runtime_conn, fake, name, now=T0 + HELD_RECHECK + timedelta(days=1))
    assert checks == [f, f]  # looked at again later: the text may have been tagged, or dropped


# ---------------------------------------------------------------- the limits

def five_families(conn):
    families = [fam(p) for p in "ABCDE"]
    name, brand_id = tracked(conn, [model(f) for f in families])
    return name, brand_id, families


def test_the_monthly_search_limit_holds_and_the_rest_wait_for_next_month(runtime_conn):
    name, brand_id, families = five_families(runtime_conn)
    fake = FakeGapAI()
    run(runtime_conn, fake, name, max_searches=3, now=T0)
    first = [s[3] for s in fake.searches()]
    assert len(first) == 3

    run(runtime_conn, fake, name, max_searches=3, now=T0 + timedelta(days=1))
    assert len(fake.searches()) == 3  # same month: nothing more

    run(runtime_conn, fake, name, max_searches=3, now=T0 + timedelta(days=31))
    later = [s[3] for s in fake.searches()][3:]
    assert len(later) == 2
    covered = {f for f in families if any(f in query for query in first + later)}
    assert covered == set(families)  # the next month searched exactly the two that were left


def test_searches_already_used_this_month_count_against_the_limit(runtime_conn):
    from crawler.gapfill import MAX_SEARCHES_PER_MONTH
    name, brand_id, families = five_families(runtime_conn)
    with runtime_conn.cursor() as cur:
        cur.execute("INSERT INTO ai_calls (purpose, brand_id, model, searches, cost_usd, created_at) "
                    "VALUES ('gapfill', %s, %s, %s, 1.98, %s)", (brand_id, HAIKU, MAX_SEARCHES_PER_MONTH - 2,
                                                                 "2031-05-02 10:00:00"))
    fake = FakeGapAI()
    run(runtime_conn, fake, name)  # the default monthly limit
    assert len(fake.searches()) == 2


def test_searches_from_discovery_do_not_count_against_the_gap_fill_limit(runtime_conn):
    name, brand_id, families = five_families(runtime_conn)
    with runtime_conn.cursor() as cur:
        cur.execute("INSERT INTO ai_calls (purpose, brand_id, model, searches, cost_usd, created_at) "
                    "VALUES ('discover', %s, %s, 150, 1.5, %s)", (brand_id, HAIKU, "2031-05-02 10:00:00"))
    fake = FakeGapAI()
    run(runtime_conn, fake, name, max_searches=5)
    assert len(fake.searches()) == 5


def test_a_dollar_cap_below_one_search_makes_no_call(runtime_conn):
    name, brand_id = tracked(runtime_conn, [model(fam())])
    fake = FakeGapAI()
    run(runtime_conn, fake, name, cap_usd=Decimal("0.005"))
    assert fake.searches() == []
    run(runtime_conn, fake, name, cap_usd=Decimal("25"))  # control: with room the same family is searched
    assert len(fake.searches()) == 1


def reserve_in_flight(conn, other_brand_id, amount):
    """An extraction batch that is on its way and has set money aside for itself."""
    page_id = make_doc(conn, other_brand_id, ["Some document text"])
    with conn.cursor() as cur:
        cur.execute("UPDATE pages SET ai_batch_id = 'batch_in_flight', ai_reserved_usd = %s WHERE id = %s", (amount, page_id))


def test_money_set_aside_for_extraction_batches_in_flight_counts_against_the_cap(runtime_conn):
    name, brand_id = tracked(runtime_conn, [model(fam())])
    other_name, other_id = new_brand(runtime_conn)
    reserve_in_flight(runtime_conn, other_id, "24.99")  # $0.01 is left under a $25 cap: less than one search's worst case
    fake = FakeGapAI()
    run(runtime_conn, fake, name, cap_usd=Decimal("25"))
    assert fake.searches() == []
    with runtime_conn.cursor() as cur:
        cur.execute("UPDATE pages SET ai_reserved_usd = 0 WHERE ai_batch_id = 'batch_in_flight'")
    run(runtime_conn, fake, name, cap_usd=Decimal("25"))  # control: with the money free again the same family is searched
    assert len(fake.searches()) == 1


# ---------------------------------------------------------------- money kept for tagging (2026-11-29)

@pytest.mark.parametrize("when,kept", [
    (datetime(2031, 5, 1), "30"),             # the 1st: all of it
    (datetime(2031, 5, 16, 12), "15"),        # half of May left
    (datetime(2031, 5, 31, 23, 59, 59), "0"),  # the month is over: nothing kept
    (datetime(2031, 2, 15), "15"),            # February is 28 days
])
def test_the_money_kept_for_tagging_shrinks_through_the_month(when, kept):
    from crawler.gapfill import tagging_reserve
    assert abs(tagging_reserve(when) - Decimal(kept)) < Decimal("0.001")


def test_a_search_waits_while_the_money_left_is_kept_for_tagging(runtime_conn):
    """$25 spent on the 1st leaves $25, less than the $30 kept for tagging: no search. On the 31st almost nothing is
    kept any more, so the money left goes to searches."""
    name, brand_id = tracked(runtime_conn, [model(fam())])
    with runtime_conn.cursor() as cur:
        cur.execute("INSERT INTO ai_calls (purpose, model, cost_usd, created_at) VALUES ('test', %s, 25, %s)",
                    (HAIKU, "2031-05-01 01:00:00"))
    fake = FakeGapAI()
    run(runtime_conn, fake, name, cap_usd=Decimal("50"), now=datetime(2031, 5, 1, 2, 0))
    assert fake.searches() == []
    run(runtime_conn, fake, name, cap_usd=Decimal("50"), now=datetime(2031, 5, 31, 22, 0))
    assert len(fake.searches()) == 1


def test_a_breeze_miss_search_is_not_held_back_for_tagging(runtime_conn):
    """A Breeze miss is Live Camera's own signal and has its own 10 a day (misses.SEARCHES_PER_DAY)."""
    from crawler.gapfill import search_family
    name, brand_id = tracked(runtime_conn, [])
    with runtime_conn.cursor() as cur:
        cur.execute("INSERT INTO ai_calls (purpose, model, cost_usd, created_at) VALUES ('test', %s, 25, %s)",
                    (HAIKU, "2031-05-01 01:00:00"))
    fake = FakeGapAI()
    assert search_family(runtime_conn, fake, brand_id, fam(), now=datetime(2031, 5, 1, 2, 0), cap_usd=Decimal("50"),
                         purpose="miss_search") is not None
    assert len(fake.searches()) == 1


def test_a_breeze_miss_search_also_asks_for_the_owners_manual(runtime_conn):
    # LIVE_CAMERA_CIRCLE D15 (open since 2026-11-23): Tech Support users need the owner's ("Use & Care") manual, and the
    # miss search asked only for "spec sheet or installation manual". Still one search.
    from crawler.gapfill import search_family
    name, brand_id = tracked(runtime_conn, [])
    f = fam("M")
    fake = FakeGapAI()
    search_family(runtime_conn, fake, brand_id, f, now=T0, cap_usd=Decimal("50"), purpose="miss_search")
    [search] = fake.searches()
    query = search[3].lower()
    assert f.lower() in query and "spec sheet" in query
    assert "installation manual" in query and "service manual" in query
    assert "owner's manual" in query and "use and care" in query
    assert search[5] == 1  # one web search, as before


class _HeldGapAI(FakeGapAI):
    """A search that waits inside find_documents until released: a gap fill that is still going."""

    def __init__(self):
        import threading
        super().__init__()
        self.inside, self.release = threading.Event(), threading.Event()

    def find_documents(self, *args):
        self.inside.set()
        assert self.release.wait(30), "never released"
        return super().find_documents(*args)


def test_a_gap_fill_for_another_brand_going_at_the_same_time_does_not_stop_this_one(runtime_conn):
    # Prod 2026-11-06 to 11-29: with 5 workers, 229 brand turns lost their whole coverage step to "Another gapfill is
    # already running" (Rheem and Greenheck on Nov 22, the one day with money). Each brand has its own lock now.
    import threading
    from crawler.gapfill import gap_fill
    from support import connect
    other = connect("runtime")  # its own transaction: brand B is seen only there, and rolled back at the end
    try:
        b_name, _ = tracked(other, [model(fam("B"))], host=f"b{uuid.uuid4().hex[:8]}.test")
        held = _HeldGapAI()
        worker = threading.Thread(target=lambda: gap_fill(other, held, brand=b_name, now=T0))
        worker.start()
        try:
            assert held.inside.wait(30)  # brand B's gap fill is in the middle of a search
            a_name, _ = tracked(runtime_conn, [model(fam("A"))], host=f"a{uuid.uuid4().hex[:8]}.test")
            fake = FakeGapAI()
            assert gap_fill(runtime_conn, fake, brand=a_name, now=T0)["searched"] == 1
            assert len(fake.searches()) == 1
        finally:
            held.release.set()
            worker.join(30)
    finally:
        other.rollback()
        other.close()


def test_a_gap_fill_for_the_same_brand_going_at_the_same_time_is_refused(runtime_conn):
    from crawler.gapfill import gap_fill, lock_name
    from support import connect
    name, brand_id = tracked(runtime_conn, [model(fam())])
    other = connect("runtime", autocommit=True)
    try:
        with other.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (lock_name(brand_id),))
            assert cur.fetchone()[0] is True  # another gap fill for this brand holds its lock
        fake = FakeGapAI()
        with pytest.raises(RuntimeError):
            gap_fill(runtime_conn, fake, brand=name, now=T0)
        assert fake.calls == []
        tracked(runtime_conn, [model(fam())], host="other.test")
        gap_fill(runtime_conn, fake, now=T0)  # every brand: the busy one is skipped, the others are searched
        assert fake.searches() and all(s[2] != name for s in fake.searches())
        with other.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_name(brand_id),))
    finally:
        other.close()
    run(runtime_conn, FakeGapAI(), name)  # control: once released it runs


# ---------------------------------------------------------------- not searched again

def test_a_miss_is_not_searched_again_for_six_months(runtime_conn):
    name, brand_id = tracked(runtime_conn, [model(fam("A")), model(fam("B"))])
    fake = FakeGapAI()  # finds nothing
    run(runtime_conn, fake, name, now=T0)
    assert len(fake.searches()) == 2

    run(runtime_conn, fake, name, now=T0 + timedelta(days=60))
    run(runtime_conn, fake, name, now=T0 + timedelta(days=179))
    assert len(fake.searches()) == 2  # still inside the back-off

    run(runtime_conn, fake, name, now=T0 + timedelta(days=185))
    assert len(fake.searches()) == 4  # six months have passed


GOOD_DOCS = {"documents": [{"url": "https://ruud.test/docs/spec.pdf", "evidence_url": "https://ruud.test/p"}]}


def test_a_search_that_found_documents_is_not_repeated_for_180_days(runtime_conn):
    name, brand_id = tracked(runtime_conn, [model(fam())])
    fake = FakeGapAI(GOOD_DOCS)
    run(runtime_conn, fake, name, now=T0)
    assert len(fake.searches()) == 1
    assert q(runtime_conn, "SELECT COUNT(*) FROM start_urls WHERE brand_id = %s", (brand_id,))[0][0] == 1  # it did find one

    run(runtime_conn, fake, name, now=T0 + timedelta(days=31))
    run(runtime_conn, fake, name, now=T0 + timedelta(days=179))
    assert len(fake.searches()) == 1  # a hit waits as long as a miss
    run(runtime_conn, fake, name, now=T0 + timedelta(days=181))
    assert len(fake.searches()) == 2


def test_documents_that_cannot_be_used_count_as_a_miss_not_a_find(runtime_conn):
    name, brand_id = tracked(runtime_conn, [model(fam())])
    unusable = {"documents": [{"url": "https://www.ahridirectory.org/x", "evidence_url": "https://www.ahridirectory.org/x"},
                              {"url": "https://elsewhere.test/spec.pdf", "evidence_url": "https://elsewhere.test/"}]}
    fake = FakeGapAI(unusable)
    run(runtime_conn, fake, name, now=T0)
    assert len(fake.searches()) == 1
    assert q(runtime_conn, "SELECT COUNT(*) FROM start_urls WHERE brand_id = %s", (brand_id,))[0][0] == 0
    run(runtime_conn, fake, name, now=T0 + timedelta(days=31))
    assert len(fake.searches()) == 1  # still inside the six month back-off


def test_a_miss_for_one_family_does_not_stop_the_others(runtime_conn):
    a, b, c = fam("A"), fam("B"), fam("C")
    name, brand_id = tracked(runtime_conn, [model(a), model(b)])
    run(runtime_conn, FakeGapAI(), name, now=T0)
    add_es_models(runtime_conn, name, [model(c)])  # a new family appears later
    fake = FakeGapAI()
    run(runtime_conn, fake, name, now=T0 + timedelta(days=30))
    assert len(fake.searches()) == 1 and c in fake.searches()[0][3]
