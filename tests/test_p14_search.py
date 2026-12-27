"""P14 (D43, D44): `./crawl ask` and `./crawl eval`. Narrow by model (or a 5+ character prefix of it), then
manufacturer, then everything; search by meaning (vectors), by words (full text) and by exact codes (section_terms),
merged by reciprocal rank; widen one level when the narrowed search finds too little. A fake embedder, no network."""
import json
import math
import os
import re
from decimal import Decimal

import pytest

from p3support import q
from test_p12_build import document, t, words
from test_p13_embed import live_document


class BagEmbedder:
    """Texts that share words get close vectors (hashed bag of words), so meaning search behaves like a weak real model."""
    model = "text-embedding-3-small"
    dims = 1536

    def __init__(self):
        self.calls = []

    def embed(self, texts):
        self.calls.append(list(texts))
        out = []
        for text in texts:
            v = [0.0] * self.dims
            for word in re.findall(r"[a-z]{4,}", text.lower()):
                v[hash(word) % self.dims] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out, sum(len(x) // 4 for x in texts)


def topic(heading, body_word, extra=""):
    return [[t(heading, 14), t(words(320, body_word) + " " + extra)]]


def manual(conn, monkeypatch, pages, brand_name=None, models=(), doc_type="install_manual"):
    doc, mid, name = live_document(conn, monkeypatch, pages=pages, brand_name=brand_name, doc_type=doc_type)
    for key in models:
        model_id = q(conn, "INSERT INTO models (manufacturer_id, model_number, model_key) VALUES (%s, %s, %s) "
                           "ON CONFLICT (manufacturer_id, model_key) DO UPDATE SET model_number = EXCLUDED.model_number "
                           "RETURNING id", (mid, key, key))[0][0]
        q(conn, "INSERT INTO document_models (document_id, model_id, model_key, manufacturer_id) VALUES (%s, %s, %s, %s)",
          (doc, model_id, key, mid))
    from crawler.kb import refresh_word_rarity
    refresh_word_rarity(conn)  # the search reads word rarity from kb.word_rarity, as the nightly run leaves it
    return doc, name


@pytest.fixture
def library(runtime_conn, monkeypatch):
    """Two makers. Ruudtest has a series manual (RA15AZ) and a model manual (RA15AZ24AJ3CA); Othertest has one manual."""
    from crawler.embed import embed_pass
    series, maker = manual(runtime_conn, monkeypatch,
                           topic("Subcooling Charging", "subcooling", "Measure liquid line temperature for subcooling."),
                           brand_name="Ruudtest", models=["RA15AZ"])
    model, _ = manual(runtime_conn, monkeypatch,
                      topic("Error Codes", "diagnostic", "Code E4 means the LO PS pressure switch opened."),
                      brand_name="Ruudtest", models=["RA15AZ24AJ3CA"])
    other, _ = manual(runtime_conn, monkeypatch,
                      topic("Subcooling Charging", "subcooling", "Measure liquid line temperature for subcooling."),
                      brand_name="Othertest", models=["XB13"])
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    return {"series": series, "model": model, "other": other, "maker": maker}


def docs(result):
    return [h.document_id for h in result["results"]]


def test_a_model_ranks_its_own_manuals_and_its_series_manual_first(runtime_conn, library):
    # D82 (user, 2026-10-29): prefer, never exclude. The other maker's twin is still there, after the model's own
    from crawler.search import ask, model_documents
    assert model_documents(runtime_conn, "RA15AZ24AJ3CA") == sorted([library["series"], library["model"]])
    result = ask(runtime_conn, BagEmbedder(), "how do I check subcooling", model="RA15AZ24AJ3CA", cap_usd=5)
    assert result["level"] == "model" and docs(result)[0] == library["series"]
    assert library["other"] in docs(result)


def test_a_partial_model_number_ranks_the_manuals_of_the_models_it_starts_first(runtime_conn, library):
    from crawler.search import ask
    result = ask(runtime_conn, BagEmbedder(), "error code list", model="RA15AZ24", cap_usd=5)
    assert result["level"] == "model" and docs(result)[0] == library["model"]


def test_a_manufacturer_ranks_its_manuals_first_and_keeps_the_rest(runtime_conn, library):
    from crawler.search import ask
    result = ask(runtime_conn, BagEmbedder(), "how do I check subcooling", manufacturer="Ruudtest", cap_usd=5)
    found = docs(result)
    assert result["level"] == "manufacturer" and found[0] == library["series"]
    assert library["other"] in found and found.index(library["other"]) > found.index(library["series"])


def test_with_neither_everything_is_searched(runtime_conn, library):
    from crawler.search import ask
    result = ask(runtime_conn, BagEmbedder(), "how do I check subcooling", cap_usd=5)
    assert result["level"] == "all" and {library["series"], library["other"]} <= set(docs(result))


def test_an_unknown_model_falls_back_to_preferring_the_manufacturer(runtime_conn, library):
    from crawler.search import ask
    result = ask(runtime_conn, BagEmbedder(), "how do I check subcooling", model="ZZ99999", manufacturer="Ruudtest",
                 cap_usd=5)
    assert result["level"] == "manufacturer" and result["widened"] == ["model"]
    assert docs(result)[0] == library["series"]


def test_an_answer_only_in_another_brands_manual_is_found_for_a_brand_question(runtime_conn, library, monkeypatch):
    # "I dont want a situation where they are working on a Ruud but because a document is not listed as part of Ruud it
    # doesnt answer" (user, 2026-10-29)
    from crawler.embed import embed_pass
    from crawler.search import ask
    other, _ = manual(runtime_conn, monkeypatch, topic("Nitrogen Pressure Test", "nitrogen",
                                                       "Pressurize the line set with dry nitrogen to 550 psi."),
                      brand_name="Othertest")
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    result = ask(runtime_conn, BagEmbedder(), "nitrogen pressure test on the line set", manufacturer="Ruudtest",
                 cap_usd=5)
    assert docs(result)[0] == other


def test_an_error_code_from_another_brand_never_beats_the_brands_own(runtime_conn, library, monkeypatch):
    from crawler.embed import embed_pass
    from crawler.search import ask
    for n in range(3):  # another maker with its own E4, worded closer to the question
        manual(runtime_conn, monkeypatch, topic("Error Codes E4", f"fault{n}x", "What does error E4 mean: E4 means the "
                                                "high pressure switch opened. Error E4. Code E4."), brand_name="Othertest")
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    result = ask(runtime_conn, BagEmbedder(), "what does error E4 mean", manufacturer="Ruudtest", cap_usd=5)
    assert docs(result)[0] == library["model"]  # Ruudtest's own E4 (LO PS), not the other maker's


def test_a_manual_shared_by_two_brands_ranks_as_each_brands_own(runtime_conn, library):
    # Q23: Ruud and Rheem publish the same PDFs; a manual found under both belongs to both
    from crawler.search import ask
    from crawler.store import manufacturer_for
    q(runtime_conn, "INSERT INTO document_brands (document_id, manufacturer_id) VALUES (%s, %s)",
      (library["other"], manufacturer_for(runtime_conn, "Ruudtest")))
    result = ask(runtime_conn, BagEmbedder(), "how do I check subcooling", manufacturer="Ruudtest", cap_usd=5)
    assert set(docs(result)[:2]) == {library["series"], library["other"]}


def test_full_text_and_codes_find_an_error_code_that_meaning_search_alone_misses(runtime_conn, library):
    from crawler.search import ask
    result = ask(runtime_conn, BagEmbedder(), "E4", cap_usd=5)  # no word of 4+ letters: the fake vector is empty
    top = result["results"][0]
    assert top.document_id == library["model"] and top.term_rank == 1 and top.vector_rank is None


def test_a_section_found_every_way_ranks_first(runtime_conn, library):
    from crawler.search import ask
    result = ask(runtime_conn, BagEmbedder(), "what does code E4 diagnostic pressure switch mean", cap_usd=5)
    top = result["results"][0]
    assert top.document_id == library["model"] and top.vector_rank and top.text_rank and top.term_rank


def test_a_hidden_manual_is_never_returned(runtime_conn, library):
    from crawler.kb import hide
    from crawler.search import ask
    hide(runtime_conn, "document", str(library["model"]), reason="bad scan", by_whom="tester")
    result = ask(runtime_conn, BagEmbedder(), "E4 diagnostic", cap_usd=5)
    assert library["model"] not in docs(result)


def test_a_hit_carries_what_breeze_cites(runtime_conn, library):
    from crawler.search import ask
    hit = ask(runtime_conn, BagEmbedder(), "E4", cap_usd=5)["results"][0]
    assert (hit.title, hit.doc_type, hit.page_from, hit.heading_path) == ("Install manual", "install_manual", 1,
                                                                           "Error Codes")
    assert "LO PS" in hit.body


def test_asking_logs_the_question_embedding_and_the_cap_holds(runtime_conn, library):
    from crawler.search import AskCapped, ask
    ask(runtime_conn, BagEmbedder(), "how do I check subcooling", cap_usd=5)
    assert q(runtime_conn, "SELECT purpose, model FROM ai_calls WHERE purpose = 'ask'") == (
        ("ask", "text-embedding-3-small"),)
    q(runtime_conn, "INSERT INTO ai_calls (purpose, model, cost_usd) VALUES ('tag', 'claude-haiku-5-5', 5)")
    client = BagEmbedder()
    with pytest.raises(AskCapped):
        ask(runtime_conn, client, "how do I check subcooling", cap_usd=5)
    assert client.calls == []


def test_the_search_sql_lives_in_one_file_breeze_can_copy():
    from pathlib import Path
    import crawler.search
    sql = (Path(crawler.search.__file__).with_name("search.sql")).read_text()
    assert "section_vectors_te3s_1536" in sql and "section_terms" in sql and "tsv" in sql
    assert crawler.search.SEARCH_SQL == sql


def meaning_plan(conn, documents):
    from crawler.search import DEPTH, SEARCH_SQL, _rows, _vector_literal
    _rows(conn, "SET LOCAL enable_seqscan = off")  # the test library is small enough to scan; ask for the indexes
    _rows(conn, "SET LOCAL enable_sort = off")  # with the tables vacuumed empty, a sort ties with walking the vector index
    return "\n".join(r[0] for r in _rows(conn, "EXPLAIN " + SEARCH_SQL, {
        "question": "breaker size", "vector": _vector_literal([0.01] * 1536), "codes": [], "documents": documents,
        "manufacturer": None, "language": "en", "depth": DEPTH, "top": 8, "max_distance": 0.8, "equipment": [],
        "boost": 1.5}))


def test_a_search_inside_some_manuals_measures_every_distance_instead_of_walking_the_vector_index(runtime_conn):
    """The HNSW index walks until it finds DEPTH rows that pass the filter: inside Rheem's 222 manuals that was 8.3 of
    8.8 s on prod, and it still missed the nearest sections (0.530 against 0.512). Measuring all 6,391 directly took
    0.31 s (2026-11-10). The whole library keeps the index."""
    assert "section_vectors_te3s_1536_hnsw" not in meaning_plan(runtime_conn, [1, 2, 3])
    assert "section_vectors_te3s_1536_hnsw" in meaning_plan(runtime_conn, None)


def test_the_words_way_finds_heading_words_through_the_heading_index(runtime_conn):
    """Checking each matched section's tsv_weighted for a heading word unpacked every one of them: 9.4 of 10 s on prod
    (245k sections, 2026-11-10). Heading words have their own index (migration 0037); the search's expression must
    match it exactly or the index is silently never used, so the expression is taken from search.sql itself."""
    import re
    from crawler.search import SEARCH_SQL, _rows
    found = re.findall(r"JOIN kb\.sections s ON (to_tsvector\([^)]*heading_path\)) @@ l\.query", SEARCH_SQL)
    assert len(found) == 1, found
    plan = "\n".join(r[0] for r in _rows(runtime_conn, f"EXPLAIN SELECT s.id FROM kb.sections s "
                                                       f"WHERE s.is_live AND {found[0]} @@ 'flame'::tsquery"))
    # which index is picked in a nearly empty table is chance (it failed 2 full runs of 5 on 2026-12-27), so the expression
    # as Postgres reads it is compared with the index's own
    index = _rows(runtime_conn, "SELECT indexdef FROM pg_indexes WHERE indexname = 'sections_live_heading_tsv'")[0][0]
    as_read = re.search(r"to_tsvector\([^)]*heading_path\)", plan).group(0)
    assert as_read in index and "WHERE is_live" in index, (as_read, index)


# ---------------------------------------------------------------- eval

def test_eval_scores_how_often_the_expected_page_is_in_the_top_five(runtime_conn, library, tmp_path):
    from crawler.search import evaluate
    sha = q(runtime_conn, "SELECT content_sha FROM documents WHERE id = %s", (library["model"],))[0][0]
    cases = [{"question": "what does E4 mean", "expect": [{"document": sha[:12], "pages": [1, 1]}]},
             {"question": "what does E4 mean", "expect": [{"document": sha[:12], "pages": [9, 9]}]}]
    client = BagEmbedder()
    report = evaluate(runtime_conn, client, cases, cap_usd=5)
    assert [c["rank"] for c in report["cases"]] == [1, None]
    assert report["hit_at_5"] == Decimal("0.5") and report["mrr"] == Decimal("0.5")
    assert len(client.calls) == 1  # all questions embedded in one request


def test_the_ask_and_eval_commands_print_their_results(runtime_conn, library, tmp_path, monkeypatch):
    import crawler.embed
    from test_p11_cli import cli
    monkeypatch.setattr(crawler.embed, "OpenAIEmbedder", BagEmbedder)
    code, out, err = cli(runtime_conn, "ask", "what does E4 mean", "--manufacturer", "Ruudtest")
    assert code == 0, err
    assert "Searched: manufacturer" in out and "Error Codes" in out and "p.1" in out
    sha = q(runtime_conn, "SELECT content_sha FROM documents WHERE id = %s", (library["model"],))[0][0]
    path = tmp_path / "eval.json"
    path.write_text(json.dumps([{"question": "what does E4 mean", "expect": [{"document": sha[:12], "pages": [1, 1]}]}]))
    code, out, err = cli(runtime_conn, "eval", str(path))
    assert code == 0, err
    assert "top 5: 1 of 1" in out


def test_eval_keeps_each_questions_rank_and_shows_what_moved_since_the_last_run(runtime_conn, library, tmp_path,
                                                                               monkeypatch):
    # 2026-10-28: after Ruud batch 6 the score fell 17 -> 16 and finding which question fell took digging
    import crawler.embed
    from test_p11_cli import cli
    monkeypatch.setattr(crawler.embed, "OpenAIEmbedder", BagEmbedder)
    sha = q(runtime_conn, "SELECT content_sha FROM documents WHERE id = %s", (library["model"],))[0][0]
    path = tmp_path / "eval.json"
    case = {"question": "what does E4 mean", "expect": [{"document": sha[:12], "pages": [1, 1]}]}
    path.write_text(json.dumps([case]))
    code, out, err = cli(runtime_conn, "eval", str(path))
    assert code == 0, err
    # kept in the document library: the repo is mounted read-only in the container
    kept = os.path.join(os.environ["DOCS_DIR"], ".eval", "eval.last.json")
    assert "first run" in out and json.loads(open(kept).read()) == {"what does E4 mean": 1}
    code, out, err = cli(runtime_conn, "eval", str(path))
    assert "no question moved since the last run" in out
    path.write_text(json.dumps([dict(case, expect=[{"document": sha[:12], "pages": [9, 9]}])]))
    code, out, err = cli(runtime_conn, "eval", str(path))
    assert "moved since the last run:" in out and "#1 -> missed  what does E4 mean" in out


def test_eval_still_prints_its_score_when_the_ranks_cannot_be_kept(runtime_conn, library, tmp_path, monkeypatch):
    import crawler.embed
    from test_p11_cli import cli
    monkeypatch.setattr(crawler.embed, "OpenAIEmbedder", BagEmbedder)
    monkeypatch.setenv("DOCS_DIR", str(tmp_path / "missing" / "library"))
    (tmp_path / "missing").write_text("a file where the folder should be")
    sha = q(runtime_conn, "SELECT content_sha FROM documents WHERE id = %s", (library["model"],))[0][0]
    path = tmp_path / "eval.json"
    path.write_text(json.dumps([{"question": "what does E4 mean", "expect": [{"document": sha[:12], "pages": [1, 1]}]}]))
    code, out, err = cli(runtime_conn, "eval", str(path))
    assert code == 0, err
    assert "top 5: 1 of 1" in out and "could not keep" in out


# ---------------------------------------------------------------- tuning: language preference

FRENCH = ("Mesurer la température de la ligne liquide pour le sous-refroidissement avant de charger le système. "
          "Le technicien doit vérifier la pression et la température avec les outils pour le réfrigérant. ") * 6
ENGLISH = ("Measure the liquid line temperature for subcooling before you charge the system. "
           "The technician must check the pressure and the temperature with the tools for the refrigerant. ") * 6


@pytest.fixture
def twins(runtime_conn, monkeypatch):
    """One maker's manual in English and its French twin, both about subcooling (a Ruud IOM and its French copy);
    and a French-only manual about a topic nothing English covers."""
    from crawler.embed import embed_pass
    en, _ = manual(runtime_conn, monkeypatch, [[t("Subcooling Charging", 14), t(ENGLISH)]], brand_name="Twintest")
    fr, _ = manual(runtime_conn, monkeypatch, [[t("Charge Sous-refroidissement", 14), t(FRENCH)]],
                   brand_name="Twintest", doc_type="install_manual")
    only, _ = manual(runtime_conn, monkeypatch, [[t("Thermopompe Piscine", 14),
                                                  t(("La thermopompe de piscine chauffe l'eau de la piscine pour "
                                                     "le confort des baigneurs et des nageurs. ") * 8)]],
                     brand_name="Twintest")
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    assert q(runtime_conn, "SELECT DISTINCT language FROM sections WHERE document_id = %s", (fr,)) == (("fr",),)
    return {"en": en, "fr": fr, "only": only}


def test_sections_in_the_questions_language_come_first_and_its_twin_in_another_language_is_left_out(runtime_conn, twins):
    from crawler.search import ask
    result = ask(runtime_conn, BagEmbedder(), "check liquid line temperature subcooling pressure refrigerant",
                 manufacturer="Twintest", cap_usd=5)
    assert docs(result) == [twins["en"]] and result["language"] == "en"


def test_when_nothing_relevant_is_in_that_language_the_same_level_is_searched_in_any_language(runtime_conn, twins):
    from crawler.search import ask
    result = ask(runtime_conn, BagEmbedder(), "thermopompe piscine baigneurs nageurs", manufacturer="Twintest",
                 cap_usd=5)
    assert result["level"] == "manufacturer" and result["language"] is None and docs(result)[0] == twins["only"]


def test_without_a_language_every_language_is_searched(runtime_conn, twins):
    from crawler.search import ask
    result = ask(runtime_conn, BagEmbedder(), "check liquid line temperature subcooling pressure refrigerant",
                 manufacturer="Twintest", language=None, cap_usd=5)
    assert {twins["en"], twins["fr"]} <= set(docs(result))


def test_an_eval_case_can_ask_in_another_language(runtime_conn, twins):
    from crawler.search import evaluate
    sha = q(runtime_conn, "SELECT content_sha FROM documents WHERE id = %s", (twins["fr"],))[0][0]
    cases = [{"question": "mesurer la température de la ligne liquide sous-refroidissement", "manufacturer": "Twintest",
              "language": "fr", "expect": [{"document": sha[:12], "pages": [1, 1]}]}]
    assert evaluate(runtime_conn, BagEmbedder(), cases, cap_usd=5)["cases"][0]["rank"] == 1


# ---------------------------------------------------------------- tuning: codes stay exact
# (tried 2026-10-27: a 5+ character code also matching longer codes it starts, RMHPHDA068 → RMHPHDA068V000; it
# made the eval worse, 20 → 19 of 25, because every section of a model's manual lists the model with some suffix)

def test_a_short_code_matches_only_itself(runtime_conn, monkeypatch):
    from crawler.embed import embed_pass
    from crawler.search import ask
    pages = [[t("Error Codes", 14), t(words(320, "fault") + " Code E45 means the outdoor fan stalled.")]]
    manual(runtime_conn, monkeypatch, pages, brand_name="Shorttest")
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    hits = ask(runtime_conn, BagEmbedder(), "E4", manufacturer="Shorttest", cap_usd=5)["results"]
    assert not any(h.term_rank for h in hits)


# ---------------------------------------------------------------- tuning: tables lost in the merge

def test_inside_a_models_manuals_its_own_model_number_is_not_a_code_match(runtime_conn, monkeypatch):
    # the monobloc manual names RMHPHDA068 on most pages; matching it there boosted every section but the table
    from crawler.embed import embed_pass
    from crawler.search import ask
    pages = [[t("Unit Dimensions", 14), {"kind": "table", "rows": [["Model", "Height", "Width"],
                                                                    ["RMHPHDA068", '35"', '36"']]}],
             [t("Water Quality", 14), t(words(320, "water") + " The RMHPHDA068 needs water pH 7 to 8.")]]
    manual(runtime_conn, monkeypatch, pages, brand_name="Owncodetest", models=["RMHPHDA068"])
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    found = ask(runtime_conn, BagEmbedder(), "what is the height of the RMHPHDA068", model="RMHPHDA068", cap_usd=5)
    assert found["level"] == "model" and not any(h.term_rank for h in found["results"])
    wide = ask(runtime_conn, BagEmbedder(), "what is the height of the RMHPHDA068", manufacturer="Owncodetest",
               cap_usd=5)
    assert any(h.term_rank for h in wide["results"])  # without the model narrowing, the code still counts


def test_a_word_in_a_sections_heading_counts_more_than_the_same_word_in_a_long_body(runtime_conn, monkeypatch):
    # the thermistor chart is a long numeric table under "Thermistor Resistance Values": words ranked it #229
    from crawler.embed import embed_pass
    from crawler.search import ask
    rows = [["Temp F", "Resistance kOhm"]] + [[str(n), f"{100 - n / 3:.3f}"] for n in range(120)]
    pages = [[t("Thermistor Resistance Values", 14), {"kind": "table", "rows": rows}],
             [t("Sensor Checks", 14), t(("Check the air sensor wiring and check each sensor plug before checking the "
                                          "board. ") * 30)]]
    manual(runtime_conn, monkeypatch, pages, brand_name="Headingtest")
    for n in range(8):  # most manuals say "check the air sensor" somewhere; few have a thermistor chart
        manual(runtime_conn, monkeypatch, [[t(f"Startup {n}", 14), t("Check the air sensor before startup. "
                                                                        + words(300, f"start{n}x"))]],
               brand_name="Headingtest")
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    hits = ask(runtime_conn, BagEmbedder(), "thermistor resistance chart for checking air sensors",
                manufacturer="Headingtest", cap_usd=5)["results"]
    best = min((h for h in hits if h.text_rank), key=lambda h: h.text_rank)
    assert best.heading_path == "Thermistor Resistance Values"


def test_question_words_side_by_side_in_a_section_count_more_than_the_same_words_apart(runtime_conn, monkeypatch):
    # guard (passed before and after the rarity weights): words together in the text are not lost to a table of numbers
    from crawler.embed import embed_pass
    from crawler.search import ask
    pages = [[t("Troubleshooting", 14), t(words(300, "fault") + " Error code 33 means the indoor temperature sensor failed.")],
             [t("Capacity Data", 14), {"kind": "table", "rows": [["Model", "Code", "Error margin"],
                                                                  ["FAHFW24A3D", "33", "2%"], ["FAHFW18A3D", "33", "3%"]]}]]
    manual(runtime_conn, monkeypatch, pages, brand_name="Phrasetest")
    for n in range(6):
        manual(runtime_conn, monkeypatch, [[t(f"Startup {n}", 14), t("The error light and the code display. "
                                                                        + words(300, f"boot{n}x"))]],
               brand_name="Phrasetest")
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    hits = ask(runtime_conn, BagEmbedder(), "error code 33", manufacturer="Phrasetest", cap_usd=5)["results"]
    best = min((h for h in hits if h.text_rank), key=lambda h: h.text_rank)
    assert best.heading_path == "Troubleshooting"



# ---------------------------------------------------------------- tuning: the manual's title counts in word search

def titled(conn, monkeypatch, title, pages, brand_name):
    doc, _ = manual(conn, monkeypatch, pages, brand_name=brand_name)
    q(conn, "UPDATE documents SET title = %s WHERE id = %s", (title, doc))
    from crawler.kb import refresh_word_rarity
    refresh_word_rarity(conn)  # a title's words count in word rarity too
    return doc


def test_a_section_whose_only_match_is_its_manuals_title_is_still_found_by_words(runtime_conn, monkeypatch):
    # the words way finds its sections through the word index, plus the sections of manuals whose title matches
    from crawler.search import search
    doc = titled(runtime_conn, monkeypatch, "Glorfindelwidget Service Manual",
                 [[t("Wiring", 14), t(words(300, "wire"))]], "Titleonly")
    titled(runtime_conn, monkeypatch, "Gas Furnace Installation", [[t("Venting", 14), t(words(300, "vent"))]], "Titleonly")
    question = "glorfindelwidget"
    hits = search(runtime_conn, question, BagEmbedder().embed([question])[0][0])
    assert any(h.document_id == doc and h.text_rank for h in hits)


@pytest.fixture
def common_word(runtime_conn, monkeypatch):
    """25 manuals, half say "quorvalve" (in more than 5% of sections, yet not in all, where it would weigh nothing);
    one of those also says "glorfindelwidget"."""
    rare = None
    for n in range(25):
        extra = ("The quorvalve is here." if n % 2 == 0 else "") + (" Check the glorfindelwidget." if n == 0 else "")
        doc, _ = manual(runtime_conn, monkeypatch, topic(f"Part {n}", f"part{n}x", extra), brand_name="Commontest")
        rare = rare or doc
    return rare


def test_a_word_in_more_than_5_percent_of_sections_is_skipped_when_the_question_has_a_rarer_one(runtime_conn,
                                                                                               common_word):
    # skipping them cut a common-word question from 1.9 s to 0.12 s on prod (2026-11-10); the Ruud eval went from
    # 17 to 20 of 25 in the top five on the Mac's library
    from crawler.search import search
    question = "quorvalve glorfindelwidget"
    hits = search(runtime_conn, question, BagEmbedder().embed([question])[0][0])
    assert [h.document_id for h in hits if h.text_rank] == [common_word]


def test_a_question_of_only_common_words_is_still_searched_by_them(runtime_conn, common_word):
    from crawler.search import search
    question = "quorvalve"
    hits = search(runtime_conn, question, BagEmbedder().embed([question])[0][0])
    assert any(h.text_rank for h in hits)


def test_a_product_named_in_the_question_finds_its_manual_through_the_title(runtime_conn, monkeypatch):
    # batch 2: water heater error-code tables beat the mini-split's for "Floating Air mini split error code 9"
    from crawler.embed import embed_pass
    from crawler.search import ask
    split = titled(runtime_conn, monkeypatch, "Ductless Floating Air Mini Split Service Manual",
                   [[t("Troubleshooting", 14), t(words(300, "fault") + " Error code 9 is maximum current protection.")]],
                   "Titletest")
    for n in range(3):
        titled(runtime_conn, monkeypatch, f"Electric Water Heater Use and Care {n}",
               [[t("Error Codes", 14), t(words(300, f"heat{n}x") + " Error code 9 means an element is open. Error codes.")]],
               "Titletest")
    for n in range(6):  # filler, so rarity weights look like a real library
        titled(runtime_conn, monkeypatch, f"Gas Furnace Installation {n}",
               [[t(f"Venting {n}", 14), t(words(300, f"vent{n}x"))]], "Titletest")
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    hits = ask(runtime_conn, BagEmbedder(), "Floating Air mini split error code 9", manufacturer="Titletest",
               cap_usd=5)["results"]
    best = min((h for h in hits if h.text_rank), key=lambda h: h.text_rank)
    assert best.document_id == split


def test_the_meaning_search_asks_the_vector_index_for_every_candidate_it_needs(runtime_conn, library):
    """pgvector's HNSW index returns at most hnsw.ef_search (40) rows before the language and maker filters, under
    DEPTH (50): the meaning list was cut short and changed with the index's state (2026-10-28: on the 25 eval questions
    the default and an exact search disagreed; ef_search 400 matched exact search, same speed)."""
    from crawler.search import DEPTH, search
    search(runtime_conn, "subcooling", BagEmbedder().embed(["subcooling"])[0][0], top=5)
    ef = int(q(runtime_conn, "SHOW hnsw.ef_search")[0][0])
    assert ef >= 8 * DEPTH and q(runtime_conn, "SHOW hnsw.iterative_scan")[0][0] == "strict_order"


def test_the_index_settings_reach_the_search_on_an_autocommit_connection(monkeypatch):
    """set_config(..., true) lasts one transaction: on an autocommit or pooled connection (maybe Breeze's) it ended
    before the search ran (review finding 5, 2026-10-28)."""
    import crawler.search
    from crawler.db import connect
    from crawler.search import DEPTH, SEARCH_SQL
    seen, real = [], crawler.search._rows

    def spy(conn, sql, args=()):
        if sql is SEARCH_SQL:
            seen.append(real(conn, "SHOW hnsw.ef_search")[0][0])  # '' once the setting is gone
        return real(conn, sql, args)

    monkeypatch.setattr(crawler.search, "_rows", spy)
    with connect("runtime", autocommit=True) as conn:
        crawler.search.search(conn, "subcooling", BagEmbedder().embed(["subcooling"])[0][0], top=5)
    assert seen and seen[0].isdigit() and int(seen[0]) >= 8 * DEPTH


# ---------------------------------------------------------------- tuning: the equipment the question names

def test_the_equipment_a_question_names_is_read_from_its_words():
    from crawler.search import equipment_types
    assert equipment_types("How long does defrost run on the ductless heat pump?") == ["ductless_mini_split"]
    assert equipment_types("Error code 33 on the R-454B wall mount mini split") == ["ductless_mini_split"]
    assert equipment_types("Water hardness limits for the heat pump water heater") == ["heat_pump", "water_heater"]
    assert equipment_types("100 gallon water heater is showing T122") == ["water_heater"]
    assert equipment_types("Minimum SEER2 for a split AC installed in the Southeast") == ["air_conditioner"]
    assert equipment_types("RTU economizer wiring on the rooftop unit") == ["packaged_unit"]
    assert equipment_types("How do I wire a heat pump to the Sky-35 controller?") == ["heat_pump", "thermostat_control"]
    assert equipment_types("What micron level should I pull the vacuum down to?") == []


def test_every_trade_has_equipment_words():
    # D83: the boost covers every Tracforce trade, not only HVAC
    from crawler.search import equipment_types
    assert equipment_types("Pool pump won't prime after cleaning the pool filter") == ["pool_filter", "pool_pump"]
    assert equipment_types("Standby generator fails to start, transfer switch clicking") == ["generator", "transfer_switch"]
    assert equipment_types("Garage door opener light blinks 3 times") == ["garage_door_opener"]
    assert equipment_types("Water softener regeneration cycle settings") == ["water_softener"]
    assert equipment_types("Ice machine making thin ice") == ["ice_machine"]
    assert equipment_types("Washer shows error F21") == ["washer"]
    assert equipment_types("Breaker keeps tripping in the main panel") == ["panel_breaker"]
    assert equipment_types("Walk-in cooler evaporator fan not running") == ["walk_in"]
    assert equipment_types("Pool heater shows HF code") == ["pool_heater"]
    assert equipment_types("Salt water generator cell cleaning") == ["pool_chlorinator"]  # not a generator
    assert equipment_types("Pressure range on the furnace gas valve") == ["furnace"]  # "range" alone is not an oven
    assert equipment_types("Remove the access panel on the air handler") == ["air_handler"]  # nor "panel" a breaker panel


def test_every_equipment_word_names_a_known_type():
    from crawler.extract import EQUIPMENT_TYPES
    from crawler.search import EQUIPMENT_WORDS
    assert {t for _, types in EQUIPMENT_WORDS for t in types} <= set(EQUIPMENT_TYPES)


def typed(conn, monkeypatch, equipment, pages, brand_name):
    doc, _ = manual(conn, monkeypatch, pages, brand_name=brand_name)
    q(conn, "UPDATE documents SET equipment_type = %s WHERE id = %s", (equipment, doc))
    q(conn, "UPDATE sections SET equipment_type = %s WHERE document_id = %s", (equipment, doc))
    return doc


def test_sections_of_the_equipment_the_question_names_come_first(runtime_conn, monkeypatch):
    # Ruud batch 6: a rooftop unit's "Heating, Cooling, Defrost" section beat the ductless manuals for "How long does
    # defrost run on the ductless heat pump"
    from crawler.embed import embed_pass
    from crawler.search import ask
    section = [[t("Defrost Cycle", 14), t(words(300, "frost") + " Defrost runs up to ten minutes and the fans stop.")]]
    rooftop = typed(runtime_conn, monkeypatch, "packaged_unit", section, "Typetest")
    ductless = typed(runtime_conn, monkeypatch, "ductless_mini_split", section, "Typetest")
    for n in range(4):  # filler, so rarity weights look like a real library
        typed(runtime_conn, monkeypatch, "furnace", [[t(f"Venting {n}", 14), t(words(300, f"vent{n}x"))]], "Typetest")
    embed_pass(runtime_conn, BagEmbedder(), cap_usd=5)
    plain = ask(runtime_conn, BagEmbedder(), "How long does defrost run and do the fans stop?", manufacturer="Typetest",
                cap_usd=5)
    assert docs(plain)[:2] == [rooftop, ductless]  # same text: the older section first, as before
    named = ask(runtime_conn, BagEmbedder(), "How long does defrost run on the ductless heat pump and do the fans stop?",
                manufacturer="Typetest", cap_usd=5)
    assert docs(named)[:2] == [ductless, rooftop]  # a boost, not a filter: the rooftop section is still there
