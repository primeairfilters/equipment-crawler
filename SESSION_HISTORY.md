# Session history

What past sessions changed, found and learned, so the next one can keep to the theme: **more crawl, faster,
efficient, accurate — lower AI cost** (CLAUDE.md). Newest first. Each entry says what was done, the evidence behind
it, and what is still open. Prod numbers come from read-only `claude_ro` queries on the prod crawler database.

## Why the theme matters right now

The crawler feeds Breeze and **Live Camera**, and Live Camera is only as good as the documents behind it. The user wants
to launch Live Camera to the public, and it is not ready because the library is missing data for the brands it
supports. The question behind every crawler session is: **how does Live Camera get the data it needs, sooner, for
less?** The brands a tech points the camera at most (Carrier, Trane, Lennox, Goodman, Rheem, York, Daikin and the
like) matter far more than brand number 350.

## Decisions the user made (2026-11-21)

- The theme above drives every crawler decision (now at the top of CLAUDE.md).
- Section embedding gets its own $5 a month **on top of** the $50 AI cap, not carved out of it.
- Models from Tracforce's own units are **not** a source for the missing-manual search yet: one customer and very few
  units. Revisit when there are more shops.
- Website search redo every 90 days with 2 web searches (cheaper redo), not just a shorter wait.
- Pending: whether to follow a robots.txt redirect to an unapproved site (see "Still open").

## What the crawler looked like on 2026-11-21 (prod)

- **Money, November 2026** (cap $50, reached on Nov 11; after that only free steps ran): link check $30.30 (of which
  $29.46 was thrown away), tagging $8.37 (16,368 batch calls, about $0.0005 each), website search $5.79, embedding
  $3.30, missing-manual search $2.29 (200 searches, about 1.1 cents each), host checks $0.01 (75 calls).
- **It runs around the clock** (Settings "Run all the time", cron hourly calls `./crawl auto --nightly`): every day
  from Nov 12 covered about 24 hours of runs. Pages downloaded per day fell from 13,693 (Nov 12) to 2,991 (Nov 21).
  Guess, not proven: it has mostly downloaded the 403 brands it knows and is now mostly rechecking.
- **The real reading backlog** is 17,238 downloaded documents waiting for tagging (15,531 PDFs, about 124,000 PDF
  pages), all on active brands. The bigger "140,471 waiting" count includes 123,000 pages never downloaded (past the
  depth limit, blocked, skipped).
- **How often things are looked at again:** a page every 30 days (`fetch.RECHECK_AFTER`), and any new link on it is
  followed right away; a brand's websites every 90 days (was 180); a missing-manual family that found nothing, after
  180 days (`gapfill.MISS_BACKOFF`).
- **New sites are mostly found for free:** when a brand's pages link to PDFs on an unknown site, the host check judges
  it with a tiny AI call. The website search only catches sites nothing links to.
- **Not leaking** (checked, all fine): the same content is not tagged twice (4,498 pages share 1,761 contents, only 2
  extra tagged, $0.01); no tagging answer hit its 16,000-token limit (0 of 17,679); no pages stuck mid-submit; no
  failed batch requests resent in a loop; 0 rejected website-search, host-check or missing-manual answers.

## Working on the crawler (practical notes)

- **Tests:** `docker compose run --rm -e EQ_DB_NAME=tracforce_equipment_testing crawler python -m pytest
  tests/<file>.py -k "<name>"`. Write the test first and watch it fail for the right reason.
- **Test traps met on 2026-11-21:** a link whose address or text has a word the rules like ("products") is taken by
  rule for free, so a test about the link check must use neutral words; with `checker=None` unsure links just wait as
  `ask_ai`; a never-fetched page row has `next_check_at` NULL (a test copying one must clear it, or the page is "not
  due"); `site_searches` has one row per brand and family, so test families must be unique.
- **Migrations:** add one in `migrations/`, apply it locally with
  `docker compose run --rm crawler python -m crawler migrate` (and the testing database with
  `-e EQ_DB_NAME=tracforce_equipment_testing`). `deploy.sh` applies it on prod.
- **Deploy:** the user runs `./deploy.sh` on the server; it refuses while a run is going. Changes take effect on the
  next run the hourly cron starts. Committing and pushing are blocked for the assistant in sessions started from the
  HVACApp repo; the user commits.
- **Prod queries** go through the read-only `claude_ro` tunnel (HVACApp memory, reference-prod-db-readonly), with a
  10-second limit per query. Matching every model against every page's text times out; aggregate one document's text
  first, or sample 20 documents at a time.
- **Testing a site from a desktop:** only with the crawler's honest name
  (`TracforceEquipmentBot/1.0 (+mailto:support+crawler@tracforce.ai)`). Never pose as a browser to get past a block.

## How to look for waste (worked on 2026-11-21)

- **Start from prod `crawl.ai_calls`, grouped by `purpose`.** Look for `rejected` answers, `output_tokens` at the
  call's limit (cut off), and the same `page_id` asked many times. That is how the link-check leak was found.
- **Split a cost before guessing at it.** Discovery looked like "the AI reading results" but the web-search fee was
  $4.74 of $5.81. Group by `searches` and read the real cost per call.
- **Count states, then check why.** "Never crawled" start pages looked like starvation; every one had run records and
  had failed for a reason (403, robots.txt, data answers, unapproved site). Query the page's `fetch_state` and
  `fail_reason` before believing a cause.
- **A reviewer's finding is a lead, not a fact.** Of the reviewers' findings on 2026-11-21, several were not happening
  on prod (stuck submits, paused-brand backlog, repeat discovery asks: all 0). Check each against prod first.
- **A shared cap stops cheap steps too.** When the $50 ran out on Nov 11, embedding (pennies) stopped with everything
  else and 48,201 already-paid sections went unsearchable.
- **Check where a limit is applied, not just its size.** The link check's 1,500 tokens were fine; 60 links per call
  was not. The sitemap's 5,000-address cap is counted before the folder filter. The tagging set-aside used the
  answer limit, not real answer sizes.
- **Follow a fix through to the end.** Raising the missing-manual search was worth little while its finds could fail
  to load; check that the next step can use what a step produces.
- **Sample before you blame.** "840 manuals over 20 pages with no models" pointed at the 20-page limit; a 40-manual
  sample showed 25 had the number in the text the AI was sent, so the AI not naming it was the main cause.
- **Three reviewers on separate parts** (AI spending, downloading, reading) found leads fast; their guesses about
  causes were wrong about half the time, so verify each on prod before building.

## 2026-12-27 (10) — First run with (8) and (9), and where to pick up

- **Run 94** (started 21:18 UTC, first with both): at 22:24 UTC Blue Star had 140 PDFs downloaded and 149 queued (0 before), Avanti
  274 new PDF links. The 38 answers and 4 clear matches were taken by run 93: Weil-McLain 65 PDFs, Hi-Velocity 48, Buderus 24.
- **December's AI limit is spent** ($55.00 of $50 + $5; last call 12-20), so new PDFs wait as `extraction_status = 'waiting'`: 28,935
  at 22:24 UTC, about $9 of January's $50. The limits stay as they are (user).
- **A file host is judged at the start of a brand's turn, before its crawl** (`auto.py` `turn`), so PDFs on a new host (Avanti's
  images.salsify.com, Concord's scene7) come one turn after the page is read. Concord's s7d9 host needs an AI check: January.
- **Refused although approved:** HTP (robots.txt), Fasco on regalrexnord.com (403; Genteq and Leeson use the same site).
- **Suggestions on the Hosts tab** (AI or rule preselecting an answer): the user decided against it.
- **Pick up here:** after January 1, check that the brands in `HVACApp/mental_notes.md` "brands that still show 0 manuals, what is
  left" went up; that Lutron's PDFs come in (about 9,570) and its bot checks stop after 5; and Armstrong and American Standard
  for duplicates (baseline rows: 12,088 and 2,876).

## 2026-12-27 (9) — Documents the crawler did not see (**deployed to prod 2026-12-27**, `2aa3a89`)

- **Why 21 brands read pages but had no PDF** (1 to 5 pages of 20 of them opened with the honest name; per brand in
  `HVACApp/mental_notes.md`): 8 answer a bot check, 4 have PDFs the crawler missed, 5 build the page with JavaScript, 4 other.
- **Links outside `a[href]`:** `extract_links` also takes PDFs from onclick, data- attributes and frames, and `is_pdf_link` knows
  scene7 `/is/content/NAME`. On the saved real pages: Blue Star 161 PDFs, Avanti 13, Caterpillar 11, Concord 9; all 0 before.
  At most 15 ms a page. An unchanged page that comes whole is searched again; migration 0051 forgets the ETags of web pages once
  (108,880) so they do, over 30 days, and makes those four brands' 1,240 pages due now. `RULES_VERSION` 6.
- **Approved sites with no start address were never asked for anything (241 sites):** their robots.txt is read once in 30 days and
  the PDFs in their sitemap are taken; from a site that is not plainly the brand's, only those naming the brand; not from sites
  approved for PDFs only. Checked first on all 236: only 6 list PDFs: assets.lutron.com 9,568, mitsubishielectric.com.au 666,
  assaabloy.com 545 (Albany: only its own), brd.tripplite.com 70, dynacodoor.us 33, myerspowerproduct.com 17.
- **Bot checks with status 200** were kept as pages read (Lutron 1,029 of 1,029). Now a failure `bot_check`; 5 in a row end the site
  for the turn. Never got around (user asked 2026-12-27: permission, uploads or an open document site instead).
- **AI cost:** no new calls; tagging Lutron's PDFs about $2.90 once.
- **Not known:** how many manuals come in from the other brands' pages; whether the browser (`use_browser`) helps the 5
  JavaScript sites. Tests: `tests/test_hidden_documents.py`; full suite 1,606 passed.

## 2026-12-27 (8) — Websites waiting for approval: recognised, listed and answered (**deployed to prod 2026-12-27**, `e3ad1e0`, then the admin)

- **Asked by the user:** why do brands show 0 manuals, and "Its not even possible to approve a host in the host tab". Prod: 120
  active brands with 0, each with 18 to 20 turns (by cause in `mental_notes.md`). 23 of them only wait for a website's
  approval; in all 207 sites on 131 brands wait. Nothing reported them while automatic approval was on.
- **Cause of 6 (a bug) and part of the short names:** `control.own_site` took the hyphen out of the brand but not of the address
  (weilmclain / weil-mclain.com) and dropped umlauts. Fixed; 3-letter brands may be followed by a plain word (tkodoors.com,
  mtu-solutions.com). On prod's 207: 14 recognised now, all the brand's own; the other 193 still wait.
- **`approve_own_sites`** looks at the waiting sites again at every run's start (free). Before, only on the day of the AI lookup.
- **Migration 0050:** `control.waiting_hosts` (0.46 s on prod), `control.host_answers` (all / near / no; the last counts, taken
  by the next run's sync), scope `near`. A run says how many wait.
- **`near`, for a parent company's site (pentair.com for Fleck):** web pages only when a start address, linked from one, or naming
  the brand in the address; PDFs from the pages read; its sitemap is not used. Not known: how many manuals that finds.
- **Admin (HVACApp):** a "Websites waiting for your answer" card on the Hosts tab. Deploy the crawler first (the page reads 0050).
- **AI cost:** none for approving. New documents cost about $0.0003 each to tag, inside the $50 limit.
- Tests: `tests/test_waiting_sites.py` (31; 20 failed first). Full suite: 1,579 passed. Admin PHPUnit: 49, 1 skipped.

## 2026-12-27 (7) — Files known to be in another language are not asked for again (**deployed to prod 2026-12-27**, `843ff97`)

- **Asked by the user:** look at the contents, not the name. Checked on 800 Speck Pumps files: the text says "not English" for
  190 of 200 de.pdf, 15 of 200 fr.pdf, 3 of 200 es.pdf (the Spanish ones are half German with some English), so both are used.
- **Contents (`crawl.py` `_known_other_language`):** a library PDF due for its check that the AI tagged as another language, or
  whose text says so when not tagged, is not asked for again; it stays in the library. One with an English page is still
  checked. Prod: 17,649 PDF pages tagged another language, 665 of a sample of 723 (92%) would stop: about 16,200 requests a
  month, about 50 worker hours at 11 s. Lookup on prod: 0.7 s for Swegon (1,617 files). **Trade-off:** a changed edition of
  such a file is not noticed.
- **Name (`language.foreign_file`, `rules.decide`, RULES_VERSION 5):** a PDF whose whole name is a language code (de.pdf,
  `%2Fde.pdf`) is neither fetched nor checked. Small letters and 12 languages only: DR.pdf, rt.pdf, al.pdf are products. Only
  Speck Pumps has them: 6,822 files, 8.1 GB, 21 hours a month. The next run judges the stored links again once (about 4
  minutes).
- **AI cost:** less, about $1 once: 2,774 waiting French and Spanish files would mostly have been tagged; `extract.py` now
  skips a waiting file by its name too.
- Tests: `tests/test_english_only.py` (9 failed first). `test_a_pdf_the_library_already_has_stays` now expects no second
  request. Full suite: 1,548 passed.
- **Run 92 at 18:36 UTC:** 141 turns done, 216 new documents. Nortek 497 new PDF rows, 331 already in the library: past
  Mammoth's 327 it brings new files.

## 2026-12-27 (6) — run 92, first checks (started 16:13 UTC, still going)

- **Nortek, 16:58 UTC:** 134 new PDF rows, all files the library had, but only 3 of them Nortek's own: the rest are Mammoth's on the
  same site (literature.nordyne.com, cause 3 below). So the changing-code fix works; this is a one-time catch-up. Mammoth has
  327 files there that Nortek did not have, so at most 327 downloads (about 11 s each, 1 hour of one worker), then one check
  a month per file. Not worth building cause 3 for Nortek; Hussmann not checked.
- Re-judging the stored links (RULES_VERSION 4) took about 4 minutes. First 45 minutes: 82 turns done.

- **Tripp Lite (17:25 UTC): fixed.** Turn of 45 seconds, 5 addresses asked (run 88: 2 h 18 min).
- **Toshiba (17:16 UTC): fixed.** Turn of 9.5 minutes, 23 pages, 22 waiting (before: 3 hours a run, 3,806 waiting).
- **Speck Pumps, new:** 6,822 of its 13,042 PDFs are named de/fr/es.pdf; 3 hours in each of runs 82 to 88. Built, see (7).

## 2026-12-27 (5) — a site that only leads away (Tripp Lite) is left after 5 addresses (**deployed to prod 2026-12-27**, `949134a`)

- **Checked first (prod, read-only):** `www.eaton.com` answers 403 to the crawler everywhere: Eaton's 55 pages and robots.txt.
  Eaton's only document was uploaded by hand. So approving it for Tripp Lite would bring in nothing. 5 of Tripp Lite's
  addresses asked live (honest name): all 302 to `www.eaton.com`. Tripp Lite has no document in the library.
- **What it would still cost:** since F4 each address waits 30 days once asked, but Tripp Lite has had no turn since (run 88), so
  its next full turn would be 750 requests (run 88: 2 h 18 min), again every 30 days.
- **Built:** `crawl.py` `LED_AWAY_AFTER = 5`: 5 addresses of a site lead to sites not approved in one turn, and that site has
  never given the brand a page (a sitemap does not count) -> the rest are left for the turn, about 1 minute. The next turn
  asks 5 others; approving the site it leads to still releases the ones asked. No address is stopped, no prod data changed.
- **Only Tripp Lite today:** the 13 other sites with 5 or more such addresses all gave pages (Arctic Spas 92 away, 345 good),
  so they are read to the end as before.
- Tests: 6 in `tests/test_refused_starts.py` (the 3 that need the change failed first). Full suite: 1,526 passed. No AI cost.

## 2026-12-27 (late night, 4) — help articles: the list says which changed (**deployed to prod 2026-12-27**, `00b5fb7`)

- **The waste:** 3,934 read article pages on 8 help centers (Trane 2,698, EcoWater 717, WaterGuru 278, AquaTru 203), each asked for
  again every 30 days at 10 s: about 11 hours a month, 7.5 of them Trane's.
- **Now (`zendesk.skip_unedited`, at the start of a brand's turn):** with 5 or more due on a site, its list is read, 100
  articles a request (Trane: 2,507 in 26 requests, about 4.5 minutes, tried once on 2026-12-27). Articles not edited since they were
  read wait 30 more days; edited ones and ones no longer listed are asked for as before. `edited_at` is used: `updated_at`
  moves with a vote (Trane's newest: updated 12-27, edited 11-04). A list that is refused, or longer than asking one by one,
  changes nothing. A new article is still found by links, as before.
- Tests: `tests/test_help_center_list.py` (6; the 4 that need the change failed first). Full suite: 1,520 passed. No AI cost.
- **Unused indexes, looked at again:** `kb.sections_live_tsv` 491 MB and `crawl.page_text_sha` 215 MB, 0 scans. Dropping them
  loses no data, but migrations may not drop an index (`tests/test_p1_migrate.py`): the user's decision.
- **App container logs:** `app`, `ai-service` and `admin-app` are recreated by each deploy, which removes their logs; only
  `db` and `redis` keep theirs. Checked on prod by the user 2026-12-27 (`du` on `*-json.log`): the largest log is 2.1 MB, so
  no limit is needed. Closed.
- **Volumes on prod** (`docker system df -v`, 2026-12-27): 32 unnamed ones with 0 links, 3.84 GB. Listed
  by the user the same day: 31 hold PHP `vendor` or `node_modules` packages, 1 is empty, made 2026-03-18 to 08-11. Only the
  development `docker-compose.yml` declares such volumes, not the prod one. The user removed all 32 by name on
  2026-12-27; `df -h /` after: 35 GB free of 96 (64% used). Closed. `equipment-crawler_eq-docs-cache` (12.33 GB) also shows 0
  links, because the crawler's containers are removed after each run: **a volume prune with `-a` would delete the layouts.**
  Crawler database volume 28.34 GB, build cache 7.29 GB.

## 2026-12-27 (late night, 3) — "All stop" switch (**deployed to prod 2026-12-27 about 06:42 UTC**, `238e083`, then the admin)

- **Asked by the user:** "create an all stop for the crawler so I can set it so it doesn't run at all", in the same window as
  "Run all the time". Migration `0049_all_stop.sql` (`control.settings.all_stop`), `clock.stopped`.
- **On:** the cron starts nothing, on the times or all the time; a run started by the cron sees it within a minute and starts no new
  work; `auto`, `run`, `gapfill` and `energystar` by hand say so and do nothing. The other settings are kept. The page
  shows a red line. Uploads wait, as the run takes them in. Postgres stays up, so Breeze and the admin pages work.
- The setting is per database, so each environment has its own.
- **Known:** the end of a run after a stop is not immediate: run 91 took 21 minutes. Not looked into.
- **Fixed:** the search test that failed 2 full runs of 5 (`test_the_words_way_finds_heading_words...`) compares the
  expressions instead of the planner's pick on a nearly empty table.
- Tests: `tests/test_all_stop.py` (7); admin PHPUnit EquipmentCrawlerTest 46, 1 skipped; the browser test passes. Full
  crawler suite: 1,513 passed, 1 failed (the test above, fixed after; its file passes).

## 2026-12-27 (late night, 2) — saved layouts gzipped, a log limit, and the kb.documents note closed (**deployed with the entry above**)

- **Layouts (`/docs/.layout`, 12 GB on prod):** `crawler/keptfiles.py` keeps new ones gzipped and reads both kinds. The old
  ones are gzipped at the end of each run, 10 minutes at most (also in a run the low disk is ending), each read back before
  its original goes. Mac's 669 files: 100.6 MB -> 18.4 MB, 5 ms each to convert, reading 1.7 -> 1.5 ms. By that rate
  prod's 142,000 take about 12 minutes, so two runs, and about 12 GB -> 2.2 GB (both estimates).
- **No rebuild:** `textextract.py` had to change, and its hash is in the build version. `keptfiles.SAME_READING` lists an
  edit that reads every PDF as before, and `reader_version()` keeps the old value (still 27/5dcd69aa). A test fails on any
  reader edit until it is listed there or the new version is accepted. After a rollback the old code does not see gzipped
  layouts and reads those PDFs again (slower, nothing lost).
- **Container log:** prod's Postgres container keeps at most 3 files of 20 MB. The crawler's run containers are removed
  with their logs. The next deploy recreates the database container: seconds without equipment search.
- **`kb.documents` read whole:** 934 full reads from 12-26 21:55 to 12-27 06:13 UTC (runs 89-91), 0.06 s each when cached and
  0.26 s when not: under 4 minutes. Not worth a change. `document_models` beside it, 585,611 full reads before the
  0046 index, had 645 more since: F7's fix works on prod.
- **Off switch, found:** with "Run all the time" off the nightly window still starts a run. The user set it to 1:00-1:01 AM,
  so there is no real off today.
- **Help articles:** 4,098 article pages on 9 sites, 2,803 on support.trane.com, each asked for again every 30 days at 10 s
  (about 7.5 hours a month for Trane). Idea: read the API's list (100 a request, with each article's updated_at) and move
  the next check of the unchanged ones without asking.
- Full suite: 1,507 passed (before the log limit, which only changes the compose file). No AI cost.

## 2026-12-27 (late night) — sitemaps: some were never read, some asked for every turn (**deployed with the entries above**)

- **Never read:** a robots.txt that names only a path ("Sitemap: /sitemap.xml") gave an address with no site, refused before
  any request. Prod: Manitowoc Ice (17 lines), Cafe, Marvair, Legrand. Now read on the site that names it. Not known until a
  run: how many manuals they add.
- **Asked for every turn:** a sitemap that redirects to a site not approved kept no row. Now it waits 30 days, as pages do.
  Small: at most 1 request a run for each of roughly 15 sitemaps.
- **Not built:** the 10 s gap before an address refused for its IP. No stored refusal has that reason (7,473 robots, 19 scope;
  25,412 older rows have no reason stored).
- Tests in `tests/test_wasted_requests.py` (2, both failed first). Full suite: 1,501 passed. No AI cost.

## 2026-12-27 (night) — requests that can only fail, and a mistake in the English rule (**deployed to prod 2026-12-27 about 06:05 UTC**, `f476419`)

- **The note "pages refused without a request are slow" was wrong.** Omron refused the same 8,330 addresses in turns of 79 s
  (runs 86, 87): under 10 ms each. Its 18 minutes in run 88 were 89 real requests; Yaskawa's 53 minutes were 283, 278 failed.
- **Fixed (`tests/test_wasted_requests.py`):**
  1. Drawings and archives named inside an address (?documentName=X.dxf, /GetFile/X.zip/964) are never asked for: 2,027
     failed ones at Yaskawa. Not pictures: CaptiveAire's web pages name one in their query.
  2. A type the crawler cannot use, never read before, waits 30 days at once (was 1, 2, 4... days): 7,177 addresses, 3 ever read.
  3. Sitemaps named for another language are not asked for: about 1,010 of IKEA's 1,669.
- **Mistake found in the English rule (4b8e5f3, never deployed):** /cs/ was read as Czech, but it is the English support
  section at Siemens (109 pages) and Miele; /it/en/, /ro/en-gb/ and /bg_en/ were skipped too. Fixed, with tests.
- **What the English rule can lose:** of 10,528 fetched rows of English PDFs linked from the skipped sections (20,015 fetched
  pages), 7,740 are also linked from other pages. The other 2,757 documents: 2,626 Secop (all 490 files per language have
  an English copy) and 131 on 14 brands (Swegon 58, Armstrong 25, Broan 14). Those stay in the library; new ones like them
  would be missed.
- RULES_VERSION 4. No AI cost. Full suite: 1,498 passed, 1 failed: `test_the_words_way_finds_heading_words_through_the_heading_index`,
  a planner's choice on a nearly empty table (its file passed 3 times of 3 after). Still open: make that test firm.
- **Run 91** ended 05:20:56 UTC, stopped by the user. Mammoth: 135 PDFs, none already in the library (run 88: 314 of 596).
  Nortek, Armstrong and American Standard had no turn. After the stop at 04:59:37 it took 21 minutes to end: not looked into.
- Still open: too_big, 1,025 addresses, among them IKEA's English sitemaps over 5 MB (never read, so its pages listed there
  are not found).

## 2026-12-27 (evening) — English only, for everything the crawler gets (**deployed with the entry above**)

- **Decided by the user:** "At this point just keep them, but I only want English for what ever the crawler gets across
  everything not just manuals". The library as it is stays (about 5,000 models have a manual only in another language: 860
  only Spanish, 4,153 only others); nothing new in another language is taken.
- **Why it happened:** the 2026-10-28 rule was built for scanned pages only. Prod: 2,684 Spanish documents (1,341 live) and
  about 13,000 in other languages (5,212 live).
- **Built (`crawler/language.py`, free, no AI):**
  1. Web pages in another language's section (/de/, /fr-ca/, /ch/de/, es.brand.com) are skipped, also from sitemaps
     (`rules.decide`, RULES_VERSION 3). Queued on prod now: Robertshaw 584, Speck Pumps 360, Sulzer 129.
  2. PDFs and office files are judged by their text, not their address: 189 of 239 documents under /es/ are English. Not
     English: no document, no tagging, not asked for again (and for a PDF no original kept).
  3. Files already waiting for tagging are checked just before money is spent on them.
  4. What the text did not settle: the AI's language tag hides it, unless a page is English or it was live before.
  Files someone uploads are taken in any language.
- **Accuracy on prod documents, against the AI's tags:** 15 of 6,000 English ones taken for another language (0.25%; some of
  those tags are wrong), 885 of 1,200 others caught for free (74%). Not clear means kept.
- **AI cost:** less: other languages are about 17% of the live sections. Not measured: the share of the waiting files.
- **Speed:** 0.37 s for a 60-page manual of full pages. The rule change re-judges all stored links once (about 3 minutes with
  every worker waiting, as in run 91). Reader version unchanged (27/5dcd69aa): no rebuild.
- **Tests:** `tests/test_english_only.py` (27; the 10 that need the change failed first). Full suite: 1,468 passed.

## 2026-12-27 (later still) — The same file under a new code is not downloaded again; Blue-White's links (**deployed 2026-12-27 03:01 UTC**, 4a8eaf3)

- **Found on prod:** 191,534 fetched PDF addresses for 139,916 files (`pages.content_sha`). Three causes:
  1. *Same address, a changing code after the `?`*, about 24,000: literature.nordyne.com 21,174 addresses for 3,091 files
     (Mammoth and Nortek; a new `lgt` per page view, 9,311 of them in the last 14 days), Armstrong `display` 5,975,
     Airtemp `lgt` 903, American Standard `refresh` 484. Mammoth and Nortek were 1,300 of run 88's 5,430 pages.
  2. *Same file at different paths:* IKEA 5,901 for 1,828, Scotsman, Hayward, Baltimore Aircoil, Perlick and others.
  3. *Two brands on one site:* Mammoth/Nortek and Hussmann, about 5,300.
- **Built for cause 1 (`crawler/samefile.py`, `_known_files`/`_same_file`/`_other_address` in `crawl.py`):** each turn learns,
  per site, the parts of an address that never change the file: 5 or more files seen under several values, 99% or more
  with one fingerprint. On prod's data `lgt`, `display`, `refresh`, `sfvrsn` score 100%; `docuid` 15%, `documentId` 89%,
  Rinnai's `path` 98.2% are not taken. One row stands for each file and is checked once a month; when due it takes the newest
  address. The code is not simply dropped: Nordyne and American Standard give no PDF without it (tested).
- **Speed:** the lookup takes 0.3 s (Ruud) to 3.3 s (Legrand) a turn on prod, the learning 0.13 s for 12,000 addresses.
- **Blue-White (`rules.PDF_LINK_SQL`, `is_pdf_link`, RULES_VERSION 2):** `?wpdmdl=NNNN` links count as PDFs: no AI question,
  taken before web pages, one step past the limit. All 576 fetched on prod were PDFs. This alone does not get its manuals:
  its site answers the server 503 with a wait of up to an hour, often after one request (0 documents so far, 58 files
  waiting). The same links answered 200 from the Mac under the same name, so the limit looks tied to the server's
  address (a guess). Since F5 the site rests and the turn ends, so it gets about one request a run: slower for this brand.
- **AI cost:** none added; the link question is saved for `wpdmdl` links.
- **Tests:** `test_same_file_new_code.py` (5, failed first), `test_download_manager_links.py` (5 of 11 failed first, 6 guard).
  Full suite: 1,441 passed.
- **To check after the next full run:** new PDF rows since the deploy. Before it: Mammoth 11,473 (highest id 888489), Nortek
  11,097 (889560), Armstrong 12,088 (868824), American Standard 2,876 (836328).
- **Money caps are reached for December** (prod `ai_calls`): embedding $5.00 of its $5 since 12-17, the rest about $50 of $50
  since 12-20. About 210,000 live sections have no vector (estimate; word search still finds them) and 24,973 files wait
  for tagging. The caps count by calendar month. **Decided by the user 2026-12-27: the limits are NOT raised** ($50 and $5 stay;
  settles F3). The waiting work goes on by itself from January 1.
- **Still open:** cause 2 (idea: stop after the headers when the site's ETag matches a stored file; ETags agree for IKEA
  1,156 of 1,156 groups, Scotsman 1,280 of 1,312, but Perlick 0; not checked: that one ETag never covers two files);
  cause 3 (reuse the other brand's copy); how to get Blue-White's 58 files (upload by hand is possible).

## 2026-12-27 (later) — Late pages past the depth limit that lead to manuals are read again (**deployed 2026-12-27 03:01 UTC**, 4a8eaf3)

- **Found on prod:** 1,729 fetched web pages on 26 brands were more than 3 days late (Rheem 595, Bullfrog 368, Lennox 168,
  Continental 124, Carel 116). They sit one step past the depth limit, read in October and November; since the work list
  (2026-12-06) `_load` dropped them. On the nine brands checked (1,601 pages) about 219 link to a document: Continental
  124, CrownTonka 75, Lennox 13, Trane 7. Manuals themselves are fine: 8 `.pdf` addresses were late in all.
- **Built (`crawl.py`):** a due page one step past the limit is read again when it links to a document, and a PDF new on it is
  taken; web pages found there stay past the limit. The others stay left out (no requests wasted).
- **Cost:** no AI for the re-check; a new manual is tagged as usual. Requests: about 219 a month on those brands,
  Continental about 20 minutes at 10 s each. Lookup on prod: 0.31 s for Carel, 0.27 s for Rheem.
- **Tests:** `tests/test_past_limit_recheck.py` (5; the two that need the change failed first; the redirect one also fails with
  its fix taken out); 588 passed in the files that use the crawl loop.
- **Run 90 saved nothing in its first 24 minutes and is fine:** 102 brands crawled, 18 pages tried; the due pages are at
  brands later in the list (Legrand 24,617, Hayward 17,962, IKEA 4,514, Toshiba 3,805, Turbo Air 2,427).
- **Still open:** how many new manuals the re-check finds (only a run shows it); why 213 late rows with no start address,
  mostly sitemap files (Chamberlain 138), are late; Doosan's 253 (redirect to a site not approved: the user's decision).

## 2026-12-27 — The deploy changed the PDF reader by accident: every document came due for a rebuild (fixed)

- **What happened:** the image was rebuilt and `pypdfium2`, which nothing pinned, went from 5.15.2 to 5.16.1 (released the
  day before). It is part of `reader_version`, so prod went from 27/5dcd69aa to 27/82ffb85d (both hashes reproduced from
  the version numbers). In run 89 (started 00:35:04 UTC) every tagged, built and live document is due again, none of the
  kept layouts count, and about 2,030 open reader problems are read again. AI cost $0, but days of reading, and only one
  brand builds at a time: by 00:52 no page had been fetched and four of five workers were waiting.
- **Fix:** `pypdfium2==5.15.2` in requirements.txt, and a test that every library in the reader version is pinned. After it
  is deployed only the documents built by run 89 (about 100 by 00:53) are due again.
- **Also from run 89, fixed in the same deploy:**
  - Workers waited for the one brand that was building (nothing crawled for 17 minutes). Now a worker that finds another
    building leaves its brand on a list and crawls on; the builder takes the list while brands are still to be crawled,
    15 minutes each, and the closing pass has the rest. `STUCK_GRACE` is back to 30 minutes.
  - Switched off at 00:57, the run ended at 01:24: the closing scan of stored text went through all 143,000 documents (due
    again after a reader change) without asking `time_up`. It asks now.
  - Migration `0048_reader_stamps_back.sql` gives the 140,756 checks and 2,011 problems that run stamped their old
    version back, so the next run does not repeat them.
- Full suite: 1,420 passed. **Deployed 2026-12-27 01:33 UTC** (ad77eca): pypdfium2 5.15.2 installed, stamps back.
- Run 89 itself: no section or coverage failures and no shared memory error; 4,895 worker seconds went to waiting
  to build against 336 to crawling. Run 90 (started 02:08 UTC) is the first with the new code: 36 brands
  started in 7 minutes while sections were built, newest section stamped 27/5dcd69aa. Still open: it had saved no page
  by then (sites were being contacted; the three brands looked at had few pages due). Check again later.
- `deploy.sh` clears Docker build cache unused for 3 days (20.7 GB had piled up on the server from every app's deploys).

## 2026-12-26 (efficiency build, **deployed 2026-12-27 00:14 UTC**, 3a6412e) — F2, F4-F7, F10-F12 built, F1's cap built, F8/F9 proposed

**After the deploy (prod):** Postgres back up 00:14:00, the 0046 index is there, and the cron's call writes
`control.disk_space` (21.1 GB free, not low). No run has used the new code yet: "Run all the time" is still off.

**First: the crawler is not running.** `control.settings.run_nonstop` was turned off 2026-12-26 20:37:31 UTC and the
window is 1:00-1:05 AM Pacific, so after run 88 it does about 5 minutes a day. The user's setting; not touched.

**Built, each test seen failing first:**
- **F2 shared memory:** the three gap-fill lists (`HAS_NO_DOCUMENT_SQL`, `HAS_NO_MANUAL_SQL`) built a Parallel Hash
  over every brand's documents, even for a brand with 0 models. `shm_size: 256m` on pg (the embedding step failed the
  same way in runs 84 and 86) and the F7 index take it away: 5 sessions at once, 64 MB and 34 errors -> 2 MB and 0.
- **F7 coverage queries:** migration `0046_document_models_maker.sql` (maker, first 5 characters, key) and
  `coverage._FAMILIES_SQL`. Prod-shaped copy: Goodman's shape 224 s -> 0.05 s, Carrier's 108 s -> 0.13 s. On prod, new
  query without the index: Lennox 6.7 -> 0.10 s, Carrier over 10 -> 0.34 s. Same answers on 8 brands.
- **F4 refused redirects:** a request that lands on a site not approved waits 30 days (other refusals 1 day), keeps
  where it landed (`pages.final_url`), and is due at once when that site is approved. Brands for the user: Tripp Lite 750
  -> www.eaton.com (139 min a run), Doosan Portable Power 264 -> www.bobcat.com (48), Briggs & Stratton 124 ->
  energy-stage.briggsandstratton.com (22), Arctic Spas 92 -> ownersmanual.arcticspas.com (18), Philips 52 ->
  www.genlyte.com (10), Gree 29 -> download.website.xin (6), Federal Industries 29 -> standex.kclcad.com (5).
- **F5 long Retry-After:** over 5 minutes, the site rests (`hosts.rest_until`) and the worker takes other work. The
  value cannot be seen any more (Blue-White's pages answer 200 now); fetches exactly 1 h apart on prod show it was
  3,600 s or more.
- **F6 Hayward:** all 7,828 of its 403s are filter addresses (`?`), 0 plain ones; plain pages answer. After 5 in a row
  on one list, the rest of that list's filter addresses wait for the next turn.
- **F9 Toshiba's extra 13 s:** every `/tic/model/X` redirects to a page already read, which was then asked for again. A
  redirect to a page read and not due now costs one request, and a queued address equal to one is not fetched: its
  3,805 waiting pages are all such. About 4,600 across brands.
- **F10/F12 step times:** `runs.summary.seconds` (run), `seconds_all_brands`, and each brand's `seconds`; two report
  lines. `PYTHONUNBUFFERED=1`. `kb.check`'s duplicates are grouped first and each manual read once: 1,461,709 pairs by
  title -> 27,170 with the same models, 54,340 manual reads -> 6,339. Time on prod not measured.
- **Why 4,141 documents wait in brands whose section step does not crash:** 8 brands (Legrand 1,619, Mammoth 888,
  Speck Pumps 764, York 351, Nortek 321, IKEA 95, Hayward 93, Turbo Air 10) crawl their full 3 hours nearly every run
  since run 78 (`brand_turns`), and the section step shared that limit, so it stopped before its first document. The
  closing pass would have taken them but crashed (F1). 8 more are single documents, 4 of them scans.
- **So sections have their own time, which is also F1's cap:** `SECTIONS_LIMIT` 15 minutes a turn,
  `CLOSING_SECTIONS_LIMIT` 1 hour, never-built documents first, `STUCK_GRACE` 30 -> 90 minutes (four other workers'
  sections waited for, and its own). At the local 0.4 s / 6 s a document that is about 2,250 / 150 documents a turn.
  Paid coverage searches keep the turn's own limit.
- **F11 (HVACApp admin):** the Runs tab gets a list without reports and asks for a run's report when it is opened (was
  5.9 MB of summaries and 3.4 MB of reports); `brand_manuals` (2.9 s: 71,000 page lookups) is served from the last
  count and recounted after the answer once 10 minutes old. The tab's per-run cost never showed: it read `spend`, the
  crawler writes `ai_spent`.
- **Two test_p14_search tests depended on table statistics** (they fail with or without this work once autovacuum has
  passed over the empty test tables): pinned with `enable_indexscan`/`enable_sort` off.
- **Tests:** full suite after everything but the pins: 1,412 passed, 1 failed (one of those two); then the 12 files
  touched: 191 passed. Admin: 4 passed. The Playwright spec (304) is changed, not run.
- **AI cost: $0 for all of it.** Coverage steps that used to fail will search again, inside the same caps.

**Proposed, waiting for the user:**
- **pg_stat_statements** (tried on a throwaway container of the same image; nothing to install):
  `-c shared_preload_libraries=pg_stat_statements` on the pg command, a restart, then as `postgres` in
  `tracforce_equipment`: `CREATE EXTENSION pg_stat_statements; GRANT pg_read_all_stats TO claude_ro;`
- **F8, same restart:** `shared_buffers` 256 MB (now 128 of a 1 GB container), `wal_compression=lz4`,
  `checkpoint_timeout=15min`, `max_wal_size=4GB`. The same page updates on a prod-shaped table wrote 626 MB of WAL
  before and 406 MB after (-35%). Not known: the pg container's memory use on prod. No restart needed: autovacuum on
  `crawl.pages` at 2% (now 20%, 132,625 dead rows); robots.txt text moved out of the `crawl.hosts` row.
- **Unused indexes, 661 MB:** `kb.sections_live_tsv` (446 MB) and `crawl.page_text_sha` (215 MB): 0 scans since 12-17
  and no query in the crawler or Tracforce uses them. Dropping is forbidden to migrations, so it is the user's call.
- **F9, turns:** once every brand has had its turn, a worker with nothing to do gives a brand that hit the 3-hour limit
  another turn. About 11 idle worker hours a run, roughly 3,900 pages at the 10 s gap. Measure again after the redirect
  fix first: it empties Toshiba's list and Hayward's filter addresses stop costing the turn.
- **Turbo Air:** a free skip word `compare`: 8,861 `/compare/N` pages x 22 s, about 54 hours a month.

**Why the models users ask about have no manual (118 Breeze searches, 44 models checked one by one):**
- **Mostly never crawled, not a tagging miss.** 29 of 44 share at least their first 4 characters with a linked
  model, nearly all in spec sheets and brochures (some are another maker's); the family name is in the text of an install or service manual for only a handful, and those are general guides.
- **Nobody asks the crawler for them:** 8 of those searches became a miss (`breeze.misses`), and only 27SCA5 and
  4TWR50 were ever searched for by the missing-manual search. The $50 cap stopped it on 12-20.
- **"Honeywell" is not a brand here** (only Honeywell Home, Resideo): both misses stopped at `close_brand`. Honeywell
  Home's 94 other PDFs are on Resideo sites; `digitalassets.resideo.com` (87) forbids all robots.
- **Sites whose robots.txt says no:** 40-odd hosts sit on trial for good because all their trial PDFs are refused:
  7,675 PDFs, checked one by one with the crawler's own rule. Carrier's `brandportal.carrier.com` 2,168 (215 already
  held from elsewhere), Hisense 1,401, Beverage-Air 1,038, Victory 686, Oatey 477. Obeyed on purpose; the per-site
  switch (`./crawl ok <host> --ignore-robots`, D67) is the user's.
- **Options:** (1) search once for every asked-about model with no manual, about 1.2 cents each, under $1 for all 44,
  and make each new one a miss; (2) add Honeywell, or point it at Honeywell Home; (3) the robots switch for Carrier's
  portal, the user's call.

**From the server (the user, 2026-12-26):** `/docs/.layout` holds 142,019 kept layouts for 142,102 PDFs, so F1's backlog
(41,898 tagged PDFs) is about 5 hours at the local 0.4 s each, and change 2 (117,190 PDFs) about 13, **if they are from the
current reader** (a file from an older one is read again; not checked). The 12-17 restart: `OOMKilled` false,
`RestartCount` 0, no kernel out-of-memory line, no container log for 04:00-04:30; Tracforce's MariaDB on the same server
has been up since 2026-10-20, so the server did not restart. **It was a 28.5-hour stop, not a restart:** run 73's last
write is 2026-12-15 23:54:44 UTC (pages, documents, AI calls all stop in that hour; Miele's turn never finished) and
nothing follows until Postgres started at 12-17 04:24:56.
**Cause, from the server's logs: the disk was full.** 23:54:38 "could not extend file ... No space left on device", 23:54:47
PANIC writing `pg_wal`, then Docker restarted the container about once a minute (exit 1) and it failed each time. On
12-17 04:22 another container on the server also could not write its log. Not known: what freed space, and whether
Tracforce lost anything. **It can happen again:** the disk (96 GB, shared with Tracforce) has 21 GB free, nothing in the
crawler checks free space, no container has a log size limit. Estimate from today's row sizes: F1's ~700,000 sections
take about 4 GB, their vectors about 6 GB more. So `max_wal_size=4GB` is withdrawn from the F8 proposal (keep 1 GB);
the 661 MB of unused indexes matters more. Sizes of the docs cache, logs and build cache on the server: not known.

**Disk guard, built the same day (the user asked for it, and for a banner):** `crawler/disk.py`. Below 10 GB free a run
stops taking new work (`clock.time_up`, asked once a minute) and ends with its report; no run starts until 12 GB is free.
The cron's call, every minute, writes `control.disk_space` (migration `0047_disk_space.sql`), and the admin Equipment page
shows a red banner from it, on its own within about a minute. It frees nothing. `/docs/.layout` is 12 GB on prod; gzip
makes the Mac's 669 files 5 times smaller, but that code is in `textextract.py`, so it goes in with F1's change 2.

**Still open:** shrinking the saved layouts, and what the other 38 GB in use on the server is; change 2 of F1 (look at `/docs/.layout` first); F3's
caps, which matter as soon as F1 deploys: the freed documents make about 700,000 sections (estimate), about $8 of
embedding against $5 a month, beside 22,413 documents waiting for tagging. **Not swept:** sitemaps, host judging,
uploads, link check per page, PDF reading per page, S3 requests, docs cache disk, container memory: they need the step
times from a run on prod.

## 2026-12-26 (late night, built, local, not deployed) — F1 fixed: a PDF the reader crashes on no longer stops the section build

- **Two changes were built, either works alone; only change 1 is in the working tree (see "Decided" below):**
  1. `kb.py` `read_original`: any error the reader's own code raises comes back as `ReaderCrashed` (an
     `ExtractError`), so the document is handled like any failed read and the list goes on: a live manual keeps its
     build, a manual not yet live is cut from its stored text (as a timed-out read always was). `_build_one` records
     the crash as an `unreadable` parse issue with the traceback, so it reaches the fix list; before, only a live
     manual's failed read was recorded.
  2. `textextract.py` `extract_layout` (line 154): the OCR lines are compared with the page's text items only; a
     table item has rows and no text. This is the crash prod has.
- **Tests, written first and seen failing with the prod error:** `test_p12_ocr.py`
  `test_the_section_build_reads_a_page_with_a_table_whose_font_cannot_be_read_with_ocr`; `test_p12_build.py`
  `test_a_pdf_the_reader_crashes_on_does_not_stop_the_documents_after_it` and
  `test_a_live_manual_the_reader_crashes_on_keeps_its_build_and_the_next_one_is_built`. Full suite with both changes:
  1,381 passed; with change 1 alone, `test_p12_build.py`, `test_p12_ocr.py`, `test_p12_reread.py` and
  `test_nightly_window.py`: 153 passed (the full suite was not run again).
- **On the real files (local, read from S3, nothing written):** with the fix, document 386 (Ruud) gives 41 sections,
  34002 (Crosley) 18, 12534 (Airtemp) 24 (it is live with 11 from the older reader).
- **What change 2 costs at deploy (found before deploying):** `textextract.py` is part of `reader_version`, so
  `build_version` moves and every tagged, built and live document goes back on the section list once (about 75,800
  built or live, beside the 42,499 already waiting), oldest first within each brand, so the waiting documents come
  after their brand's older ones. Timed locally on 12 Ruud manuals (average 16 pages): 0.4 s a document when the
  layout is kept in the docs cache, 6 s when the PDF must be read again; that is about 8 hours or about 126 hours
  for 75,800, one document at a time (`one_build`). Unchanged sections only take the new stamp, but that is an UPDATE
  of every `kb.sections` row (1.24 M rows, 1.8 GB). Every open reader parse issue is also read again once
  (`issues.retry`). AI cost $0: unchanged sections keep their vectors. **Not known:** whether prod's docs cache volume
  holds the kept layouts (needs a look on the server: `ls /docs/.layout | wc -l` in the crawler container), and the
  time per document on prod.
- **Change 1 alone moves no version:** nothing is rebuilt, the 72 brands' lists go on from the next run, the crashing
  PDFs keep their old build or get stored-text sections, and each shows as a parse issue.
- **Would it reach what users ask? Real Breeze searches against the stuck manuals (prod, read-only):** the main
  app's `breeze_tool_calls` for `search_equipment_knowledge`, `live_find_unit` and `live_search_equipment`, 2026-10-26
  to 12-23: 118 calls, 93 naming a model, 48 distinct models. Each model's key was matched to `kb.document_models` by
  the coverage rule (equal, or one a 5+ character prefix of the other), not_equipment and hidden left out.
  - **15 calls (7 models) name a model that has a stuck document; for 13 of them (5 models) the stuck one is an
    install or service manual and no such manual is live:** Carrier 27SCA560A003 (6 calls, 2026-12-11: an install
    manual, spec sheets, a brochure, nothing live), Johnson Controls GAW14L42C23SA / C33SA (6 calls, 2026-11-22, the
    user's own sticker test: an install and a service manual, nothing live), Carrier 24ANB748A003 (1 call: a service
    manual stuck, 5 other documents live). Spec sheets or brochures only: Carrier 59TN6A060C..., A.O. Smith GCR-50 400.
    Those 15 calls came from 3 companies, 6 conversations.
  - For scale: 39 calls name a model with a live document, but only 1 call's model has a live install or service
    manual linked to it; 40 calls name a model with nothing linked in the library at all, which no section fix helps
    (the crawler never got or never tagged a document for it).
  - **Limits:** a model link is not the only way Breeze finds a page (its search also reads section text), so "no
    live manual linked" does not mean the search returned nothing; what each search returned was not read. The sample
    is small and includes the user's own testing.
- **Decided 2026-12-26 (the user: "go with what you think is best"): change 1 ships alone.** Change 2 and its test
  were taken back out of the working tree, so no version moves and nothing is rebuilt. Change 2 goes in with the next
  reader change, so one rebuild of everything pays for both. To put it back: in `extract_layout`'s last loop pass
  `_added` the text items only, `[i["text"] for i in pages[n] if i["kind"] == "text"]`, with a test that feeds
  `extract_layout` a page holding an unreadable-font text item and a table item (see
  `test_the_section_build_reads_a_page_whose_font_cannot_be_read_with_ocr` for the shape). Until then the crashing
  PDFs keep their old build or get stored-text sections, and each is an open `unreadable` parse issue whose error
  starts "the PDF reader crashed".
- **Risk in the first runs after change 1 deploys (not measured on prod):** the 42,499 waiting documents are built
  one at a time under `one_build`, 0.4 s each with a kept layout and 6 s each without (the local timing above): about
  5 hours or about 70 hours in all. A brand with thousands waiting (Armstrong Fluid Technology 4,429, Pentair 2,301,
  Multiquip 2,181) can hold the section step for hours in its turn while other workers wait for the lock. **Capped
  the same day:** 15 minutes a turn, an hour in the closing pass (entry above).
- **Not checked since the 21:19 UTC deploy:** whether runs started again (no run 89 by 22:03 UTC, when earlier runs
  started within a minute of the last one ending).
- **Still open:** deploy of change 1 (when the user asks); before change 2, a look at prod's `/docs/.layout`; F1's
  embedding cost once the sections exist (F3).

## 2026-12-26 (night) — efficiency sweep of the whole run, measured on prod (read-only; no code changed)

The user asked for one systematic sweep: every step of a run and every admin query, measured on prod, ranked by cost,
before any fix is picked. Findings are numbered in the order of what they cost the Live Camera/Breeze user first, then
time, database work and money. Each has its evidence and what is still unknown. **Nothing here is fixed yet.**

**How it was measured:** `claude_ro` through the tunnel with `PGOPTIONS=-c jit=off`; `pg_stat_*` counters cover
2026-12-17 04:24 UTC (`pg_postmaster_start_time()`, the last Postgres restart) to 2026-12-26 21:55, 9.7 days and 14
runs (75-88). `pg_stat_statements` is **not installed** (`pg_extension` has only plpgsql, vector, pg_trgm) but is
available (`pg_available_extensions`); turning it on needs `shared_preload_libraries` on the pg command line and a
Postgres restart, then `CREATE EXTENSION` by the owner. Until then per-query cost can only be inferred from table
counters and EXPLAIN.

### F1. One PDF the reader crashes on stops a brand's whole section build, every run: 42,499 tagged documents have no sections

- **What the user loses:** 42,499 documents that were downloaded and tagged (tagging paid for) have never been cut
  into sections, so Breeze and Live Camera cannot find them: 7,831 install manuals (196,061 pages), 2,786 service
  manuals (115,794 pages), 3,520 parts lists, 20,681 spec sheets. Among the brands users ask about: American Standard
  2,043, Johnson Controls 1,629, Gree 1,231, LG 937, York 309, Carrier 300, Nortek 276, Bosch 122, Trane 94, Daikin 91.
  For scale the library has 53,941 live documents. 38,000 of the 42,499 were tagged on or after 2026-11-30.
  Query: `kb.documents d WHERE state='tagged' AND doc_type IS NOT NULL AND NOT EXISTS (sections for d.id)`, grouped by
  doc_type, by manufacturer, by week of `updated_at`.
- **Evidence it is one crash per brand:** every run's `runs.summary->'needs_you'` has "sections for <brand> failed:
  KeyError: 'text'" for 68-74 brands (runs 74-88; 72 in run 88) and "sections failed: KeyError: 'text'" for the closing
  all-brands pass. 38,351 of the 42,499 waiting documents belong to those 72 brands; `sections_built` was 0 in 8 of the
  last 11 runs.
- **Cause, reproduced locally on a prod file** (Airtemp, document 12534, sha ce4e3c13..., a 20-page install manual,
  read from the shared S3 library with `kb.read_original`): `textextract.py:154`, in `extract_layout`,
  `_added(lines, [i["text"] for i in pages[n]])` raises KeyError when a page sent to OCR also holds a table item
  (table items have `rows`, no `text`; the page gets there through the `unreadable_font` test on line 148).
  `kb.read_original` only catches `ExtractError`, so the KeyError leaves `build_and_publish`, and `auto.py`'s `step`
  reports it and moves on. The list is in document id order, so every document after the crashing one in that brand
  is never reached: Airtemp's 12535-12546 wait behind 12534.
- **Walked for two more brands (2026-12-26, later):** the real build list of each (the `build_and_publish` query with
  prod's version 27/5dcd69aa, in id order) read locally with `kb.read_original`, stopping at the first error. Ruud:
  470 documents in the list, the first one, document 386 (40 pages), raises the same KeyError at
  `textextract.py:154`. Crosley: 380 in the list, the first one, document 34002 (30 pages), the same. So in all three
  brands checked the crash is the first document of the list and nothing behind it is reached. Ruud's list also shows
  the backlog is bigger than "never sectioned": only 8 of its 470 have no sections, the other 462 carry sections from
  an older reader and wait for their rebuild. The count of such documents over all brands is not known (the query
  passes the 10 s limit).
- **Also wasted every run:** the crashing document is read again in every brand turn (40 s for 12534 locally) by each
  of the 72 brands, and again in the closing pass.
- **Not known:** how many distinct documents crash (at least one per failing brand; a fix will show the next kind of
  crash, if any); how the first build of 12534 on 2026-11-07 got past it (its sections carry the older reader
  27/ed9d80cc, so the OCR branch is newer than that build). The other 4,149 waiting documents sit in 14 brands whose
  section step does not fail; why they wait is not checked yet.
- **AI cost of a fix: none for sections** (free). The freed sections then need embedding: see F3.

### F2. Postgres runs out of shared memory for parallel queries: coverage fails for 3-18 brands a run

- `needs_you` carries "coverage for <brand> failed: DiskFull: could not resize shared memory segment ... to 16777216
  bytes: No space left on device" (CONTEXT: parallel worker) 3-18 times a run in runs 75-88 (0 in run 74), and once
  "embedding what last night built failed" with the same error (run 84). That is Docker's default 64 MB `/dev/shm`:
  `docker-compose.prod.yml`'s pg service sets no `shm_size`. A brand whose coverage step fails gets no coverage row
  and no gap-fill or site search that turn.
- **Not known:** which query asks for the parallel workers (coverage.measure or gap_fill; needs EXPLAIN of each).

### F3. Money caps stop the library: 22,413 documents wait for tagging, about 154,000 live sections have no vector

- December (`ai_calls` since 12-01, by purpose): tagging $29.42 (96,069 batch calls, $0.0003 each), gap-fill $9.93
  (818 searches, 343 returned links), website search $9.21 (243 brands, $0.038 each), embedding $5.00 (436,398
  vectors), link check $1.40, host check $0.04. The $50 cap was reached on 2026-12-20, embedding's $5 on 2026-12-17;
  runs 78-88 spent $0.00. The price table was checked against the Claude docs the same day (Haiku 5.5 $0.10 / $0.50
  per million, 5x above 100,000 prompt tokens): the logged costs are right.
- **Waiting now:** 22,413 documents in state `new` with no doc_type (200,794 pages); at December's $0.0003 a call that
  is about $6.90 of tagging. Live sections about 892,515 (`pg_class.reltuples` of `sections_live_order`; the exact
  count passes the 10 s limit) against 738,794 live vectors: about 154,000 sections Breeze's meaning search cannot
  find, about $1.80 at December's rate ($5.00 / 436,398 = $0.0000115 a section).
- **F1's backlog will need embedding too:** its section count is not known until the sections exist. At the library's
  average (892,515 live sections / 53,941 live documents = 16.5) it would be about 700,000 sections, about $8; an
  estimate, the waiting documents are mostly short spec sheets.
- Not leaking (checked): 0 tagging answers at the 16,000-token limit (max 9,691), 3 rejected of 96,069, 252 pages
  tagged more than once (0.3%).

### F4. A start address that redirects to a site not approved costs a real request every turn: about 4 worker hours a run

- **Tripp Lite, solved:** its 750 sitemap addresses on `tripplite.eaton.com` answer 302 to `www.eaton.com`
  (`curl` with the crawler's name on one address, 2026-12-26: 302 -> `https://www.eaton.com/us/en-us/products/...`),
  and `www.eaton.com` is `waiting` in `brand_domains` for Tripp Lite. `fetch.py` `_fetch` sends the request, follows
  the redirect, and `_target` raises `_Refused("scope")` on the second hop. Run 88: 752 refused, 0 fetched, 2 h 18 min
  (11 s each, the site gap). `hosts.last_request_at` for tripplite.eaton.com moved through its whole turn.
- **Same pattern by timing (redirect not checked per brand):** Doosan Portable Power 264 refused in 47.5 min, Briggs &
  Stratton 128 in 22 min, Arctic Spas 92 in 17.7 min, Philips 53 in 9.7 min, Federal Industries 38 in 5 min: all
  about 11 s a refusal and 0 fetched. Together with Tripp Lite that is 4.0 of run 88's 4.67 worker hours in turns that
  fetched nothing (of 35.4). Refusals that send nothing are fast: Amana 136 in 1.9 min, Omron 8,330 in 18 min.
- **This corrects the 2026-12-26 build note below:** "a refusal sends no request" is false for a redirect refusal, so
  the new 'refused' row with no `next_check_at` is still tried, with a request, every turn. The reason it stores will
  be `scope`. No run has used the new code yet (run 88 ended 21:18 UTC, deployed 21:19, no run 89 at 22:03).
- **The user's call per brand:** approve the redirect's site for the brand (Eaton's whole site would then be crawled
  as Tripp Lite), or stop the start addresses.

### F5. A site that answers 503 with a long Retry-After holds a worker for the whole 3-hour turn

- Blue-White Industries: runs 80, 83, 84 and 88 each spent 3 h 00 min for 4-7 pages fetched (run 85: 1 h for 2);
  its waiting pages carry `http_503`. `fetch.py` `_retry_gap` takes Retry-After up to 3,600 s and `_wait_gap` sleeps
  it out in 10 s steps inside the worker, so one of the 5 workers does nothing else. 3 worker hours a run when it
  happens (4 of the last 9 runs).
- **Not known:** the Retry-After value the site sends (not stored; the home page answered 200 to the crawler's name on
  2026-12-26 22:10 UTC).

### F6. Hayward: 77% of its 3-hour turn goes to pages the site answers 403

- Run 88: 1,034 requests, 794 failed. `pages` for Hayward: 7,830 `failed` with `http_403` (fail_count up to 5),
  17,966 `queued`, 2,272 `over_limit`, nearly all on `www.hayward.com`; only 60 pages of that host were fetched in
  run 88 (180 came from `commerce.hayward-pool-assets.com`). A 403 does not count as a site failure
  (`host_failure` is 429 and 5xx only), so the site never rests. About 2.2 worker hours a run on 403s.
- **Not known:** whether the 403 is for every address or for a kind of address (group `pages.url` by path prefix), and
  how many of the 17,966 queued will also be 403.

### F7. The coverage step scans kb.document_models with no usable index: seconds per brand, with parallel workers (the step F2 fails in)

- `coverage.families` (`_COVERED_SQL`) and `store.HAS_NO_MANUAL_SQL` / `HAS_NO_DOCUMENT_SQL` filter
  `document_models` by `manufacturer_id`, which has no index (only `(document_id, model_id)` and
  `(model_key, document_id)`). EXPLAIN on prod for Lennox: a parallel seq scan of `document_models` and a
  materialized seq scan of all 865,668 `public_models` rows, per family. Timed on prod (jit off): Goodman 0.87 s,
  Lennox 6.7 s, Carrier over the 10 s limit. It runs in `measure` every turn for each of the 134 brands with a list,
  again in `recount`, and in gap-fill.
- Table counters since 2026-12-17: `document_models` 585,611 seq scans reading 130 billion rows; `public_models`
  2,076 seq scans, 2.1 billion rows; `kb.documents` 56,720 seq scans, 2.4 billion; `kb.models` 16,619, 1.24 billion;
  `document_urls` 20,665, 1.27 billion; `ai_calls_2026_12` 12,877, 1.46 billion. The database wrote 171 GB of temp
  files (47,029 files) in 9.7 days with `work_mem` 4 MB.
- **Not known:** the step's total time per run (no per-step timing is recorded), and which of the other seq-scanned
  tables belong to which query; `pg_stat_statements` would say.

### F8. Database memory and cleanup

- `shared_buffers` 128 MB (default) in a 1 GB container; database 25 GB (`kb.sections` 7.1 GB, vectors 6.0 GB,
  `page_text` 4.7 GB, `page_links` 4.0 GB, `pages` 1.4 GB). `pg_stat_io` since 12-17: client backends read 79.7 M
  blocks (608 GB) and parallel workers 58.0 M (443 GB), 95 M buffer evictions, and backends wrote 3.2 M blocks and
  made 1.24 M fsyncs themselves; cache hit 89.4%.
- WAL: 61 GB in 9.7 days (6.3 GB a day), 8.2 M full-page images; `checkpoint_timeout` 300 s, `wal_compression` off.
- `crawl.pages`: 1,093,738 updates in 9.7 days (113,000 a day, 29% HOT) for about 190,000 fetches, 5 autovacuums
  (every 2 days), 132,625 dead rows, 56% of blocks all-visible. `kb.documents` 38% all-visible, `kb.models` 30%.
- `crawl.hosts`: 1,302 rows, 574,729 updates, 868 autovacuums, 13 MB heap: every request updates the host row two
  or three times and a robots.txt under about 2 kB sits inline, so it is rewritten each time.
- Postgres restarted on 2026-12-17 04:24 UTC with crash recovery (`pg_stat_io` has a `startup` row with 64,786
  reads). **Not known:** why (the container's memory cap is the first thing to check, on the server).
- Unused since 12-17 (`pg_stat_user_indexes`, 0 scans): `sections_live_tsv` 446 MB, `page_text_sha` 215 MB,
  `page_text_pkey` 56 MB, `public_models_pkey` 44 MB, `models_model_key_trgm` 12 MB; `crawl.crawl_runs_2026_11` 38 MB
  holds no live rows. Not checked: whether Breeze or a monthly job uses any of them outside this window.

### F9. One 3-hour turn per run leaves a fifth of the workers idle while 8 brands hold 55,000 waiting pages

- Run 88: 403 turns, 283 under 1 s; 8 turns ended at the 3-hour limit and took 24.0 of the 35.4 worker hours (5,601
  of 7,285 fetches). Waiting after the turn: Legrand 24,617, Hayward 20,238, IKEA 4,514, Toshiba 3,805, Turbo Air
  2,427, Mammoth 1,351, Nortek 1,318. Workers were in a crawl 35.4 of 46.4 available hours (run 87: 39.3 of 57.8;
  run 86: 39.8 of 55.9).
- **Toshiba:** its turn fetched 469 pages in 3 h (23 s a page against the 10 s gap; `toshiba.com` only), and each
  fetched page adds more queued pages than the turn clears (773 -> 3,805 over runs 81-88). 257 of its pages failed
  `bad_content_type`. **Not known:** where the other 13 s a page goes (PDF reading, or the link check).
- A backlogged brand gets 3 hours in each run of 9-11 hours, so its site is asked a third of the time the 10 s gap
  would allow.

### F10. The 40 minutes after the last brand turn (run 88: 20:38:40 -> 21:18:17)

- 20:38:40 -> 21:02:05 (23 min): the last worker's steps after its crawl (tagging, sections, coverage);
  `control.crawl_workers` shows worker 3 going idle at 21:02:05. Which step is not recorded.
- 21:02 -> 21:10 (8 min): closing sections pass (fails on F1's document), word rarity, embedding, prune, misses.
  `kb.word_rarity` is rebuilt whole when refreshed: 10.2 M row inserts and 10.0 M deletes since 12-17 for a
  1.7 M row table.
- 21:10:25 -> 21:13:25 (3 min): parse-issue scan (`issue_checks` rows stamped 21:10:25; `issue_report` 21:13:25).
- 21:13:25 -> 21:18:17 (5 min): `kb.check`. Its duplicate test joins live documents on manufacturer and title:
  1,461,709 candidate pairs on prod, 1,166,628 of them one title (Secop "Technical Data Compressor", 1,528
  documents), and `_shared_text` reads both documents' sections for each pair that also has the same models. The
  result (19,232 pairs) is only printed, first 10, in the run report.
- **Not known:** the split inside each window; a per-step time in `runs.summary` would settle all of F10.

### F11. Admin Equipment page (prod, jit off, real columns selected)

- Brands tab: main query 0.58 s, `brand_coverage` 0.11 s, `brand_manuals` 2.9-3.3 s (the slow one left).
- Runs tab: 60 runs with report and summary, 10.2 MB per load (0.24 s in the database; 85 kB report + 85 kB summary a
  run). Parse issues tab: 2,300 rows, 0.87 MB. Hosts 0.26 MB, start pages, workers, settings: under 0.25 s each.
- `control.brand_status`'s slow columns (`crawl_state`, `pages_waiting`, `manuals`): the only reader left is the
  admin controller, which no longer selects them (HVACApp 4cf2434b); crawler tests still read them. `./crawl status`
  (`brands.py:222`) has its own SQL.

### F12. Smaller items

- **Run output:** the Dockerfile sets `PYTHONDONTWRITEBYTECODE` but not `PYTHONUNBUFFERED`, so a run's printed output
  stays in the buffer until the process ends.
- **`pg_stat_statements`:** see the top of this entry; it is the one change that would turn the "not known" lines of
  F7, F8 and F10 into numbers.
- **Not swept yet:** sitemaps (requests per run), host judging, uploads, link check per page, PDF reading time per
  page, S3 requests, disk in the docs cache volume, memory of the crawler container. `crawl.brand_turns` times only
  the crawl, so the other steps of a turn have no time recorded.

## 2026-12-26 (built, local, not deployed) — refused addresses keep a row; a cheap Brands tab status (0045)

- **Crawler:** `crawl.py` `_StartCrawl._refused` (called from `_visit`): a refused fetch now keeps a 'refused' row with
  `fail_reason` (robots, scope, rest, ip...). An address with no row (a start) gets one; a row never fetched is marked
  and its reason kept; a page fetched before is left as it is (as before). It is still tried on the next turn (the
  waiting query already takes refused rows with no `next_check_at`), so an approval or a robots change acts at once; a
  refusal sends no request, so no later retry time was added.
- **0045:** `control.brand_crawl_state` (id, crawl_state) for the Brands tab: crawling = a page queued, a page due, or
  an active start added since the brand's last turn began (`start_urls_brand_created` index); paused / removed /
  waiting / discovering as brand_status. Its SELECT run on prod before the deploy (jit off): 0.85 s cold, 0.11 s warm,
  vs 7.0 s for brand_status's crawl_state; 146 crawling vs 203 (the 57 are brands whose only "unvisited" starts are
  refused; brand_status will agree once their turns write the rows).
- **Side effect, checked:** coverage.measure's "queued" test (coverage.py ~203) also counted row-less starts, so brands
  whose starts are all refused can now reach phase `upkeep`; phase is only printed in the run report and sent to the
  admin page, which does not show it. `control.start_page_status` shows a refused row as 'crawling', the same as a
  missing row did.
- **Known gap:** a start added before the last turn that the turn never reached (its 3-hour limit) and that has no row
  shows "current" if nothing else is queued or due. Toshiba is such a brand but stays "crawling" on its queued pages.
- **Tests:** `tests/test_refused_starts.py` (7), written first and seen failing on the old code; with
  test_p11_crawl, test_admin_control, test_admin_start_pages, test_coverage, test_work_list: 81 passed.
- **Deploy order:** crawler first (`deploy-crawler`, makes the view), then the HVACApp admin (`deploy-admin`): the admin
  page reads `control.brand_crawl_state`, so an admin deploy first would break the Brands tab.

## 2026-12-26 (later) — deep dive: why the Brands tab's "Crawling" check is slow, and 1,024 start addresses never fetched (prod, read-only)

- **The slow part left** is crawl_state's "an active start address with no page row" test (8.8 s with JIT off, as the
  admin page runs it). 1,024 active start addresses on 80 active brands (made before 2026-12-26 12:00) have no page row.
- **Why they have no row: refused, and a refusal writes nothing.** `crawler/fetch.py` `_fetch` returns
  `Result("refused", ...)` for rest / robots / scope / ip without saving a page (lines ~594-597), and `crawl.py`
  `_visit`'s `UPDATE pages SET fetch_state = 'refused' ... AND fetched_at IS NULL` only touches a row that exists. So a
  refused start is put in every turn again (`_load` treats "no page" as due) and its reason is never kept. Evidence: in
  79 of the 80 brands, run 88's summary "refused" count is at least the brand's never-fetched starts (2,588 refused in
  all vs 1,024). The one exception, Toshiba, is not refused: its turns end at TURN_LIMIT (3 h) every run and its queue
  grows (pages_waiting 773 -> 3,805 over runs 81-88), so its newest starts are never reached.
- **Split:** 926 on approved sites (status approved, scope all), 94 on sites still `waiting` (scope refusal, expected),
  4 other. Stored robots.txt (Protego, TracforceEquipmentBot) blocks only 48 of the 877 on robots-200 hosts. Tripp Lite
  is 750 of them: sitemap starts added 2026-12-10, 0 fetched since, its site answers with network errors and a 504
  (pages rows); its robots.txt allows them and its address is public, so the reason is still unknown (a guess: the
  site blocks bots).
- **The Brands tab:** `pages_waiting` is computed and sent but shown nowhere (EquipmentCrawlerPage.jsx has no use of
  it), 4.1 s with JIT off. A "status as of the brand's last turn" idea was checked and dropped: it disagreed with today's
  status for 146 of 403 brands (88 with rechecks come due since the turn, the rest the refused starts above).
- **Still open:** the refusal reason per address is not stored anywhere; Tripp Lite's real reason; Toshiba falling
  behind its 3-hour turn.

## 2026-12-26 — the admin Brands tab timed out on prod; index 0044 (deployed 2026-12-26 21:19 UTC)

- **After the deploy, on prod (claude_ro, EXPLAIN ANALYZE):** the queued-or-due check now uses the new index (BitmapOr,
  2,658 buffers for 321 brands), but crawl_state still took 8.6 s. The rest is the other "crawling" test, "a start
  address not yet visited": 40,969 index probes into pages_brand_id_url_sha_key with 30,668 heap fetches and 21,788
  blocks read from disk. The local test missed it: its start_urls was empty. Why the heap: only 58,397 of 103,868
  pages blocks are all-visible (last autovacuum 2026-12-25 01:44, 132,625 dead rows), and shared_buffers is the default
  128MB against a 1.4 GB table. Still open: which fix (more vacuum on crawl.pages, more shared_buffers, or a cheaper
  start-address test); none tried yet.

- **What the user saw (2026-12-23):** the Equipment page's Brands tab loaded nothing, then said "Could not reach the
  crawler database." The crawler itself was fine: run 83 going, 7 of 100 connections in use (pg_stat_activity).
- **Cause, measured on prod (claude_ro, 10 s limit):** `control.brand_status`'s `crawl_state` alone ran past 10 s.
  Its "crawling" test is `queued OR (due AND fetched/failed)`; only the queued half had an index, so the plan scanned
  every page of each brand by `brand_id` (EXPLAIN on prod: Index Scan using pages_fetch_state, Index Cond brand_id
  only). Prod then: 847,078 pages (1.4 GB), 10,874 due over 127 brands, 67,017 queued over 57 brands.
- **Fix:** `migrations/0044_brand_status_due_pages.sql`, a partial index `pages_brand_due (brand_id, next_check_at)
  WHERE fetch_state IN ('fetched','failed')`. The view can't change (the additive guard forbids REPLACE), and it
  doesn't need to: with the index the planner checks both halves by index (BitmapOr).
- **Measured locally** on the testing database, inside a transaction that rolled back, with 904,000 prod-shaped pages
  (400 brands): before, the same plan as prod and 1.2 s warm; after, BitmapOr on pages_fetch_state + pages_brand_due,
  14 ms, and the same 171 crawling / 229 current. Prod reads from disk, so its "before" is much slower than 1.2 s.
- **Still open:** the tab's other two slow parts on prod: `pages_waiting` 3.7 s and `brand_manuals` 3.2 s (in
  HVACApp mental_notes.md). Building the index on prod takes a write lock on crawl.pages while it builds (1 s locally
  for 904,000 rows); `deploy.sh` already refuses while a run is going.

## 2026-12-07 — work list live on prod, first phase 3 numbers (run 70, 6 h in; prod read-only)

- **Deployed:** migration 0043 at 05:46:48 UTC; run 70 (first on the new code) started 05:48:03. The once-only
  re-decide of stored rule decisions was done by 05:55 (`rules_applied.rules_version` 1), under 7 minutes.
- **Run 68 final** (`crawl_runs` 2026-12-04 16:12 → 12-06 21:49): 9,766 crawls, 56,663 fetched, 229.6 worker h, 11.3 h
  in crawls that fetched nothing, 247 pages per worker hour. (The 2026-12-06 entry's 7,175 / 55,573 / 225.9 h were
  taken mid-run.)
- **Run 70 at 12:05 UTC:** 39 turns, 34 finished, 30.4 worker h, 6,060 pages fetched (`pages.fetched_at` ≥ 05:48) =
  199 per worker hour. **Time in turns that fetched nothing: 0.00 h** (5 such turns, each under a minute), against
  11.3 h in run 68 and 18.7 of 39 h in run 63.
- **Same brand, old vs new:** run 70 started with brands that have no `crawl_runs` rows since 2026-10-01 except York
  (oldest first), so only York has an old-code turn to compare: run 63, 0 fetched in 180 min; run 70, 460 fetched in
  186 min. Run 68's brands have not come up yet. Re-check this when they do.
- **Long gaps between fetches (a lead, cause not known):** five long turns (York, Yaskawa, Zoeller, Resideo at about
  3 h, Braeburn at 139 min) spent 42–98 min in gaps over 60 s between one fetch and the next (`lag(fetched_at)` per
  brand), while the median gap stayed 11–13 s. Run 68's six busiest brands had 0–6 min in such gaps. Not settled:
  these brands are PDF-heavy (Zoeller 306 of 363 fetches were PDFs), so it may be PDF download and reading time rather
  than the work list; compare a PDF-heavy brand from run 68 before blaming either. It is why pages per worker hour is
  lower than run 68's. Yaskawa ended its turn with 6,493 pages still waiting.
- **Database:** `pages` +38,046 updates, +20,571 inserts, +2.17 M index scans from 05:55 to 12:05 (6.2 h) = about 6,200
  updates an hour. There is no per-hour figure for the old code (only lifetime totals were recorded), so this is the
  new baseline, not a before/after.
- **CPU:** hourly average 36–59% from 06:00 to 12:00 UTC (CloudWatch), about the same as run 68's daily 33–53%;
  `CPUSurplusCreditBalance` sat at its 576 maximum through 08:00, so overage is still being charged. No CPU gain shown
  yet.
- **16:07 UTC (10.3 h in):** 48 turns, 43 finished, 50.3 worker h, 9,370 fetched = 186 per worker hour; still 0.00 h in
  turns that fetched nothing (7 such turns). `pages` +56,591 updates since 05:55 (about 5,550 an hour).
- **Long-gap lead, narrowed:** run 68's five most PDF-heavy brands with 300+ fetches (88–100% PDFs) also spent 5–42 min
  in gaps over 60 s (Mammoth 42.1, Secop 28.9, Lancaster Water Group 25.4), so the old code had them too on PDF brands.
  Run 70's are bigger (42–98 min), so the work list is not cleared; the cause is still unproven.
- **CPU got worse, not better:** hourly average 53–61% from 12:00 to 16:00 UTC; `CPUSurplusCreditBalance` at its 576
  maximum every hour; `CPUSurplusCreditsCharged` about 369 credits in the 10 hours from 06:00 to 16:00 UTC, about
  37 an hour or roughly 885 a day, against 632 on run 68's worst day (Dec 5). At the billed $0.05 per vCPU-hour that is
  about $0.74 a day. A guess, not checked: turns now fetch the whole time instead of idling in walks, so there is more
  PDF reading per hour. Splitting CPU between Postgres, PDF reading and Python needs a look on the server.
- **Per-brand against run 68 is about 17 h away:** run 70 goes oldest-first; 273 of 403 active brands were in run 68,
  none of the 48 turns so far, and about 82 more non-run-68 brands come first at about 4.7 turns an hour.
- **Where the CPU goes (16:27 UTC):** the user's `docker stats --no-stream` on prod: crawler run container 107.9% CPU,
  crawler Postgres 0.2%, every Tracforce container under 4%; five 1-second `pg_stat_activity` samples showed 0 active
  crawler queries. So it is the crawler's own process, not the database. PDF pages read per hour
  (`sum(pages.page_count)` of PDFs by `fetched_at` window): run 68 4,536 (241,518 in 53.2 h), run 70 5,873 (62,599 in
  10.7 h), +29%; PDFs were 31% of fetches in run 68 and 40% in run 70. That matches the overage rise (+40%) and the long
  gaps (text reading and OCR, `textextract.py`, run inside the worker between fetches), but one snapshot plus a
  correlation is not proof. Caveat: `fetched_at` is overwritten on refetch, so run 68's counts are pages last fetched
  in run 68.
- **Still open (phase 3):** per-brand fetched counts against run 68; prove the PDF-reading cause (one variable at a
  time); the spec's As-built. **Decided by the user 2026-12-07: no CPU cap**; keep the speed for about $0.21 a day more
overage than run 68 (about 885 vs 632 credits a day, projected from 10 h).
- **2026-12-08 03:50 UTC (22 h in, run 70 still running):** 143 turns, 138 finished, 98.0 worker h, 20,957 fetched
  (`pages.fetched_at` >= 05:48) = 214 per worker hour; 0.06 h in turns that fetched nothing (35 such turns). `pages`
  +143,570 updates since 05:55 (about 6,550 an hour).
- **Per brand against run 68 (first look):** run 68's brands started coming up at 22:26 UTC; 45 have a finished run 70
  turn. Run 68 spent 1,625 min on them for 5,324 fetched (197 an hour); run 70 spent 1,015 min for 4,385 (259 an hour,
  +31%). 16 brands fetched more, 21 fewer. Of the 21 with fewer, 17 ended their turn with 0 pages waiting, so they ran
  out of due pages (run 68 fetched them 1–3 days earlier) rather than being cut short; 4 had pages left.
- **CPU, full UTC day:** `CPUSurplusCreditsCharged` 734 on Dec 7 (00:00–05:48 was run 69 on the old code) against 632 on
  Dec 5, about $0.61 vs $0.53 a day; 732 credits in the 21 h from 06:00 Dec 7 to 03:00 Dec 8 (about 35 an hour, 836 a
  day). Hourly CPU average 30–58% from 16:00 to 03:00 UTC.

## 2026-12-06 (later) — the work list is built (CRAWLER_WORK_LIST.md phases 1 and 2, local; not deployed)

- **What changed:** `crawl.run()` gives each brand one turn (`_BrandTurn`, end of `crawl.py`) that loads its work from
  `pages`: every active start address whose page is due, then waiting rows (`queued`, `over_limit`, retry-ready
  `failed`/`refused`, due rechecks, `beyond_depth` rows back in reach), in D10's order (new PDFs, new pages, rechecks,
  refused). Links are followed only on pages fetched in the turn. Feed start addresses keep the old per-start walk.
- **The walk's other jobs, now where they happen:** `redecide()` re-decides stored rule decisions when a learned rule is
  made (`_learned`), when `set_keyword` changes a keyword (`brands.py`), and once when `rules.RULES_VERSION` moves
  (`apply_rules_version`, claimed by one worker through `crawl.rules_applied`); host approvals release held PDFs at the
  start of each turn (`_release_held`); `ask_ai` links are asked from the list (`_ask_waiting`); "steps left" per page
  (`pages.steps_left`, D9) replaces the per-start depth, and a known page that gains steps has its stored links read once
  (a RELINK item; each row can only rise a few times).
- **Also:** writes that change nothing are skipped in the turn's link handling; the automatic run has no page cap
  (`AUTO_MAX_PAGES = None`); `--max-pages` caps the brand's turn; turns are recorded in `crawl.brand_turns`
  (`crawl_runs` keeps its history); the host judge's `REACHABLE` reads steps left; `./crawl status` lost "start
  addresses hit the page limit" and its "waiting" count now includes `over_limit`. Migration `0043_work_list.sql`
  (additive), applied locally to both databases.
- **Measured (local benchmark, rebuilt from the 2026-11-30 description, not kept):** 20 start pages to the same 30
  pages of 70 links, crawled, then crawled again an hour later with nothing due: old walk 124,922 queries in 188.6 s,
  work list 13 queries in under 0.01 s, 0 requests both ways.
- **Tests:** `tests/test_work_list.py` (16: 8 failed against the old walk for the expected reasons, 7 guard behaviour
  the walk already had, 1 watched fail with its fix taken out); 36 test files that run the crawl loop or touch the changed code: 680 passed. Expectations
  changed only where D4/D8 meant it (per-start cap and `over_limit` → brand cap and `queued`; `crawl_runs` →
  `brand_turns`; the status line), plus fake `_crawl`s taking the new `run_id`. The other 46 test files were not run.
- **Self-review fixes before calling it done:** a link the AI said yes to from the list kept no start address (its
  pages would never have been listed; test added, watched fail with the fix removed); `beyond_depth` web pages one
  step past were loaded every turn only to be dropped (SQL now leaves them out); feed rows kept off the list.
- **Prod, not done yet:** deploy after run 68 ends (`./deploy.sh` refuses during a run). The first turn after the
  deploy re-decides every stored rule decision once (276,586 rows on 2026-12-06; estimated a minute or two, not
  measured on prod) while other workers wait on the `rules_applied` row. Then phase 3: hours fetching nothing,
  pages fetched per worker hour, `pages` updates per day, CPU credits and surplus charges, per-brand fetched counts
  against run 68.

## 2026-12-06 — deeper dive on the walk of known pages, before choosing a fix (prod, read-only)

- **Run 68** (started 2026-12-04 16:12, still going): 7,175 site crawls, 55,573 pages fetched in 225.9 worker hours,
  only 11.3 h in crawls that fetched nothing (5%, against 48% in run 63). 270 of 403 active brands reached so far. With
  a backlog to fetch, busy brands are held by the 10 s gap per site (`fetch.py:36`): Navien 964 pages in its 3 h turn,
  about 11 s a page. 85.6% of a brand's fetches in run 68 came from its busiest site (53,035 fetches, 184 brands), so
  overlapping the gaps of a brand's other sites would gain at most about 14%.
- **The backlog the walk exists to reach:** `crawl.pages` now holds 6,429 fetched pages due for their 30-day recheck,
  but 84,292 pages already decided "crawl" and never fetched: 15,191 `queued` and 69,101 `over_limit` (depth 2: 23,958,
  depth 3: 41,535; most in Hayward 11,397, Mammoth 11,169, Legrand 7,370, IKEA 6,994). Each turn reaches them again only
  by re-walking the known tree from every start address. 201 crawls in run 68 hit the 200-page limit with 178,053 links
  left.
- **What the walk costs the database:** `pg_stat_user_tables` (never reset): `pages` 88.9 M row updates for 437 K
  inserts, only 8.0 M of them HOT (9%), so 91% rewrite index entries; 3.66 billion index scans on `pages`, 1.04 billion
  on `page_links`. Most of that is the walk's lookup, link re-insert and same-decision UPDATE (2026-11-30 benchmark: 3
  queries per link).
- **The server pays for it:** prod is a t3.medium (2 vCPU, burstable, `unlimited` credits). CPU averaged 38–66% (peaks
  100%) since run 68 started; the CPU credit balance has been 0 since 2026-12-04 16:00 UTC, and AWS charged 598 surplus
  credits on Dec 5 (58.9 on Dec 4, 0 on Nov 30–Dec 3). That CPU is shared with the Tracforce app. Not split yet: how
  much is Postgres versus PDF reading and Python.
- **Options weighed (none built yet):** (A) one walked-list per brand per run (depth-aware) + skip writes that change
  nothing: about 9× fewer link visits and about a third of the queries per link, keeps every behaviour. (B) take each
  turn's work straight from `pages` (due rechecks, `queued`, `over_limit`, retry-ready `failed`, `ask_ai`) and only
  walk the links of pages actually fetched; the walk's other job, re-deciding stored links when the rules change (822
  learned rules were added the week of 2026-11-30), then needs its own path. Hybrid: B every turn, plus a full walk of a
  brand only when its rules changed since its last walk or 30 days passed, with A's savings on that walk. More workers
  (`auto.py:38`, 5) would crawl more brands at once, but the CPU is already past its baseline.
- **What a fetch is worth (run 68, since 2026-12-04 16:12):** PDFs 15,627 fetched, 15,376 became documents (98%); web
  pages 37,960 fetched, 1,193 became documents (3%), so a web page is worth its links. Newest 1,500 web pages fetched
  (mostly first fetches): 725 (48%) link to at least one PDF (depth 1: 289/652, depth 2: 404/820). Oldest 1,500
  (mostly 30-day rechecks): 29 (1.9%) gained a PDF link first seen in run 68, 0 of 345 at depth 3+. The waiting backlog
  is 24,442 PDFs (19,891 `over_limit` + 4,551 `queued`, nearly all rule-decided) and 59,966 web pages. Today's heap
  is depth first, so a depth-3 PDF waits behind depth-2 web pages and is the first thing the 200 limit cuts.
- **Spec:** `HVACApp/Obsidian Tracforce/CRAWLER_WORK_LIST.md`, locked 2026-12-06 (D1–D10): the turn's work comes from
  `pages`, known pages that aren't due are not walked; first fetches before rechecks; "steps left" per page.

## 2026-11-30 — run 63, the first "run all the time" run after the fixes (prod, read-only)

- **Run 63** started 2026-11-29 23:52 and was still going at 20:49 the next day: a full turn for every brand (113 so
  far, C through Z and round to A). 7,809 site crawls, 3,495 pages fetched (676 PDFs), **554 new documents, no new
  parse issues**. Re-read: 20 checks, no locked PDF read again (seen at 00:14).
- **Money:** no AI calls since the run started, as expected. November crawler spend is $49.9998 of the $50 cap
  (`ai.monthly_spend`); the $3.96 for embedding is on its own allowance. 622 fetched pages wait for tagging until Dec 1.
  The run will still be going at midnight UTC, the first real test of "a run reads the month at the time".
- **Waste found: 18.7 of the 39 worker hours went to crawls that fetched nothing.** A page that isn't due is not
  fetched, but its stored links are walked again, once per start address (`crawl.py:127`, fresh `seen` set), and
  pages not fetched don't count toward the 200-page limit, so only the 3-hour turn limit ends the walk. AAON's whole
  turn (179 start addresses, 1 page fetched; 5 to 6 h a day on Nov 20, 21, 28 and 29 too) and York's whole turn (49
  start addresses, 0 fetched) went this way. Query: `sum(finished_at-started_at) FILTER (WHERE pages_fetched=0)` on
  `crawl.crawl_runs` since the run's start. Written up in the HVACApp mental notes; not fixed.
- **Where the walk's time goes (dug into the same day):**
  - **Repeat walks.** A recursive query over `page_links` from each start page (depth-limited, through fetched pages
    with a crawl decision) gives what one full pass walks. Over all 403 active brands that's 62.2 M link rows, or
    6.9 M if each page were walked once per brand turn (9× fewer). AAON: 27,196 page visits over 665 distinct pages,
    4.5 M link rows against 44,473 (100×). York 13×, American Standard 10×, Hansgrohe 15×, Carrier 8×, Rheem 4.7×,
    Lennox 4.4×.
  - **Per link, about 2.5 ms on prod.** AAON's Nov 30 turn walked 166 start pages, 4.3 M link rows in 10,799 s.
  - **Database round trips.** A local benchmark (20 start pages to the same 30 pages of 70 links, crawled, then
    walked again with nothing due) made 0 requests and 130,444 queries, about 3 per link: the `_row` lookup, the
    `_link` insert of a link already stored, and an UPDATE writing the same decision or `beyond_depth` again. 39 of
    the 47 s (profiled) were spent waiting on Postgres. Prod's `pages` table shows 82.7 M row updates for 275,190 rows.
  - **AI cost: none to speak of.** Since the 2026-11-22 link-check fix: 1,152 link checks, 41 re-asks of a page
    already asked (about $0.006).
- **Reading prod while a run is going:** a worker's crawl rows can sit in an open transaction until its brand's turn
  ends. At 20:47 the read-only login saw 1 AAON crawl row (started 17:48, not finished); at 20:49, after the turn
  limit, it saw all 179. `pg_stat_user_tables` counters also stood still for 75 s while two workers held open write
  transactions (`pg_locks`). A crawl that looks stuck may just be uncommitted; `control.crawl_workers` shows which
  brand each worker is on.

## 2026-11-29 (late night) — gap-fill's free text check: after the money check, and remembered

- **Measured on prod (claude_ro):** one `_holds_text` check for a family that is not in our text
  (`SELECT 1 FROM crawl.page_text WHERE body ~ ... LIMIT 1`; page_text 1,300 MB, 656,898 rows, no index on body)
  passed the 10 s limit. It ran before the money check, so every brand turn with no money left still made one, and
  a family whose text we hold (`held_text`, never stored) was checked again on every turn. Not measured: how many
  families are held, or the full time of one check (over 10 s).
- **Built (the user, 2026-11-29):** `gapfill._can_pay` (the money check, also used by `_search`) now comes before the
  free check; a family found in our text is remembered in the new `crawl.gapfill_held_text` (migration
  `0042_gapfill_held_text.sql`) and checked again after `gapfill.HELD_RECHECK` (30 days: the text may have been
  tagged by then, or dropped). A family not found is searched next and then waits `MISS_BACKOFF`, so it is not
  stored. $0 in AI. Tests in `test_p5_gapfill.py` (no check with no money; a held family checked once, then again
  after 30 days), both watched fail first. Full suite: 1,355 passed.
- Mental notes: removed the CAD/zip note (prod: no such downloads since 2026-11-15, 1,912 skipped by the rule) and the
  flaky photo test note (fixed in 3b4797e), with the user's OK.

## 2026-11-29 (night) — three free fixes before turning runs back on

The user's point: with "Run all the time" on there is no gap to deploy, so the free fixes go first. All $0 in AI;
each test watched fail first. Full suite: 1,353 passed.

- **A run reads the month at the time** (`auto.run_auto`: `now` may be a clock function; by default the real clock).
  The brand's own budget, the coverage step (gap-fill, the public list, site search), the miss sorting and the
  report's "this month" read `current()`; the report's start time and "new since" keep the start. Test
  `test_coverage.py::test_a_run_going_at_midnight_on_the_1st_searches_with_the_new_months_money` (November over the cap
  and the brand's $5; the turn after midnight searches 3 families booked in December). Failed before with the brand
  over budget, and with the coverage step alone put back to the start time (0 searches).
- **The Breeze-miss search asks for the owner's manual too** (`gapfill.WANT_MISS`: "spec sheet, installation manual,
  service manual or owner's manual (use and care)", still one search); closes the 2026-11-23 open item.
  ENERGY STAR families with no document keep `WANT_ANY`. Test in `test_p5_gapfill.py`.
- **The nightly re-read reads a PDF with no text once per reader version** (`documents.reread_unread`, recorded in
  `issue_checks` as 'reread' for every PDF the reader ran on, failed or not; `reread` returns `tried`), and never one
  whose parse issue is needs_password. Prod 2026-11-29: of the 127 such PDFs, 21 are locked, 91 have a reader issue
  at the current version, 15 none. After deploy each is read once more (20 a run), then left until the reader
  changes. Prod's runs already write `issue_checks` (37,968 garbled_text rows, latest 2026-11-29 23:13). Tests in
  `test_p12_reread.py`. Not measured: the time it saves per run.
  **Seen working on prod (run 63, 2026-11-30 00:13 UTC):** 20 `issue_checks` 'reread' rows at reader 5dcd69aa1302,
  none of them a locked PDF, and no locked PDF read again this run; 86 left, so about 5 more runs, then none until
  the reader changes. Mental note removed.
- **Still open:** approving `literature.nordyne.com` for Nortek and Mammoth (known host, not approved, 0 pages;
  `./crawl ok literature.nordyne.com --brand "Nortek"`, the same with `--brand "Mammoth"`).

## 2026-11-29 (evening) — prod parse issues after the deploy (read-only)

- **Open on prod:** 118 mostly_scanned, 8 unreadable (5 PDFs PDFium can't open, "Data format error": Swegon, Carrier,
  DoorKing x2, Daikin; 2 broken .docx; 1 .xlsx out of memory), 4 cut_at_page_limit (DEIF, 1,056 to 1,140 pages over the
  1,000 limit), 21 needs_password, 1 retrying since Nov 14 ("Bid Drawings 25.MWB008-DG.pdf", 92 MB upload).
- **None fixed by this session's or the last session's changes:** no reader code changed since 2026-11-12 (d10f2a5);
  run 62 (the new code) met the same problems with the same reader version (5dcd69aa1302).
- **`times_seen` is not a count of reads for every kind:** mostly_scanned is recorded by the nightly scan
  (`issues.scan`), so its 2,181 counts scans. unreadable and needs_password are recorded where the file is read.
- **Speed note (HVACApp mental_notes.md):** `documents.reread_unread` reads 20 of the 127 PDFs with no text again every
  run, 0 recovered in runs 55 to 61, including the password-locked ones.
- **Which can be fixed, checked the same day** (files fetched with the crawler's name, read with the crawler image's
  libraries, then deleted):
  - **Mostly scanned (118): nothing to read.** Grohe 66 (picture-only install sheets; the stored text of one is 120
    characters, the cover's code and numbers), DEIF 18 (2D/3D drawings, "green passports"), A.O. Smith 11 energy
    labels, Arlington 7 line drawings, exploded views, a Lennox `blank.pdf`. 61 are 1 page. Ebara (98 pages, 47 read)
    and 3M (22, 10 read) are part-read. No HVAC manual for the brands users ask about.
  - **Password (21): all ClimateMaster (`files.climatemaster.com/69-*.pdf` and others), really locked.** PDFium and
    pdfminer both refuse it with no password; the file has 40-bit standard encryption (R 2) with a user password.
  - **PDF won't open (5): broken on the maker's own server.** The sites serve the same bytes today. Carrier
    OM40GJD-03FR (French) ends mid-stream; Swegon's brochure is cut at exactly 4 MiB with no `%%EOF`; Daikin
    ss-dm80vc (spec sheet) has no /Root. qpdf (pikepdf) could repair none. DoorKing (2) not fetched, same error.
  - **Office files (3):** Daikin's .docx is a corrupt zip at the source; Swegon's 25 MB EPD .xlsx ran out of memory;
    CaptiveAire's "DCV Specification.docx" is **Strict Open XML** (relationships under `purl.oclc.org`), which the
    docx reader does not take: the only reader-fixable one, an engineer's spec, 1 file on prod.
  - **Cut at 1,000 pages (4): DEIF** generator manuals, 1,056 to 1,140 pages; 88 to 95% was read.
  - **Seen on the way, not followed up:** DM80VC (Daikin furnace) counts as "has a manual" only through the One+
    thermostat guide and a vent kit sheet (`HAS_NO_MANUAL_SQL` takes any install manual naming the model), so its
    own install manual is never searched for.
- **Models covered only by an accessory's manual, looked into the same day** (prod, per manufacturer to stay under
  10 s; the same prefix and owner-title rules as `HAS_NO_MANUAL_SQL`, which only gap-fill uses):
  - Of ~15,000 not-hidden models that count as "has a manual": 10,053 are covered by a manual of their own
    `equipment_type`; 2,864 are accessories or thermostats themselves; 1,352 only by a manual of another type, mostly
    near-synonyms the tagger mixes (ductless_mini_split / heat_pump / packaged_unit / air_conditioner), so type
    equality is not a usable rule; 422 ENERGY STAR models have no type (385 covered by an equipment manual).
  - **Covered only by `accessory` or `thermostat_control` manuals: 340 models, 214 families** (303 typed + 37
    ENERGY STAR). Real gaps among them: Daikin furnaces (DM80VC, DC80VC, DC96VC... 31 models) through the One+
    thermostat guide, Broan fans (14) through a radiation damper guide, Goodman/Daikin MBVK air handlers. Many others
    are accessories typed as equipment (remotes BRC944B2A08 and KSACN0101AAA, a Gree power cord, controller
    modules), or the product's own manual typed accessory (Greenheck ABD dampers' IOM, 53).
  - Searching all 214 once: at most $2.65 (1.24 cents a family), then the 180-day wait.
  - **Built (the user chose option A, 2026-11-29):** in `store.HAS_NO_MANUAL_SQL` a manual typed `accessory` or
    `thermostat_control` (`store.ADD_ON_TYPES`) covers only a model of those types; a model with no type counts as a
    unit. A free rule, used only by gap-fill. Tests in `test_p5_gapfill.py`: the 5 "should now be searched" cases
    (a furnace or untyped model under an accessory or thermostat manual, an ENERGY STAR unit under a thermostat
    guide) failed before it; the "still counts for its own kind" cases fail with the accessory-model exception taken
    out. Full suite: 1,349 passed. **Check after deploy:** gap-fill searches for families like DM80VC/DC96VC
    (Daikin), and how many of the 214 find a manual (14% before, 2026-11-22).

## 2026-11-29 (later) — which brands the missing-manual searches reach, researched before building (prod, read-only)

The user wants the missing-manual searches to go first to the brands Live Camera and Breeze users ask about. Nothing
built yet; the options went to the user.

- **Which brands users ask about (2026-11-29):**
  - `breeze.misses`: only 2 rows ever (Carrier, Ideal; 2026-11-07 and 11-14). Too few to steer anything.
  - The main app's own log (MariaDB `breeze_tool_calls`, tools `search_equipment_knowledge`, `live_find_unit`,
    `live_search_equipment`, 2026-10-26 to 11-25): 84 calls from 3 companies (PrimeAirFilters 48, TODD,S A/C 19,
    Cesar's Palace 17). By brand: Rheem/Ruud (+ "Rudd") 26, Fujitsu 12, Lennox 7, Ideal 5, Johnson Controls 5, Trane 4,
    Carrier 3, one each for Cooper & Hunter, Gibson, Nordyne, ADP, Excel; 19 with no brand.
  - Units in Tracforce (`unit_readings.data->manufacturer`): about 157 units with a make, in 8 companies
    (PrimeAirFilters 113). Rheem ~50 (written 4 ways), Trane ~25 (with American Standard), Carrier 22 (one company),
    Greenheck 6, Goodman 5, ADP 4, Lennox 3, Daikin 3.
  - **The crawler cannot read any of the main app's data** (no MariaDB anywhere in the crawler). It sees only
    `breeze.misses` and the admin page (`control.*`).
  - ADP, Nordyne, Gibson, Heat Controller and Excel are not crawl brands at all.
- **Missing-manual searches ever, by brand:** Rheem, Trane, Lennox, York, Johnson Controls, Daikin, Greenheck,
  Mitsubishi Electric, LG: **0**. Carrier 40, Bryant 40, Ruud 23, American Standard 20, Goodman 18, Fujitsu 2.
  Families due now (not searched in the last 180 days; found models with the trade filter, plus ENERGY STAR models
  with no manual before their category filter, so an upper bound): Ruud 760+81, Carrier 425+113, Daikin 434+61, York
  415+70, Goodman 344+24, Greenheck 284+9, Rheem 259+155, American Standard 247+38, Bryant 212+77, Trane 185+72,
  Fujitsu 78+113, Lennox 26+141, Johnson Controls 0+80, Amana 0+49: about 4,750 families, ~$59 at 1.24 cents,
  more than the 2,000 searches a month allows.
- **How the order works today:** brand turns go oldest `last_turn_run` first, then admin priority, then id (P24).
  All 403 brands are priority 0 except the two `[E2E]` test brands (3). Each turn does at most
  `GAP_SEARCHES_PER_RUN` (20). Since the tagging reserve, gap-fill money comes free as a trickle (about $1 a day), and
  each search takes it from whichever brand's turn is going, so the queue order steers only the first run after the
  reset. The brand's own $5 a month also stops its searches (York reached $9.92 in November, $9.73 of it link check
  from the old leak).
- **Found: two workers collide on the gap-fill lock.** `gapfill.gap_fill` takes one lock (`crawler-gapfill`) and
  raises "Another gapfill is already running" when another worker holds it; the whole coverage step then fails for
  that turn (no searches, no site search, no coverage count). **229 turns of 132 brands since the 5 workers began
  (2026-11-06)**, up to 51 a run (run 58). Among them Rheem and Greenheck on Nov 22 (run 52, the one day with money),
  Carrier twice, Lennox twice, American Standard 3 times. **Fixed the same day (the user's go-ahead):** one lock
  per brand (`gapfill.lock_name`), so workers on different brands never block each other. The same brand twice is
  still refused (`./crawl gapfill --brand` beside the nightly run), and `./crawl gapfill` for every brand skips a brand
  being filled elsewhere (`summary["busy"]`). Trade-off: two workers starting together may each go a few searches past
  the 2,000 a month (each counts at its start); the dollar cap is read before every search. Tests in
  `test_p5_gapfill.py`: a real gap fill for brand B held mid-search on a second connection while brand A's runs
  (failed before with the prod error "Another gapfill is already running"), and the same brand refused (checked it
  fails with the lock check off). Full suite: 1,336 passed, 1 failed (the known flaky EXPLAIN test in
  `test_p14_search.py`). Committed (726f3d7) and deployed by the user 2026-11-29, with the tagging reserve and the
  other 2026-11-29 fixes. **Check after deploy:** no "Another gapfill is already running" lines in run reports.
- **Why Trane made 0 searches on its Nov 5, 8 and 9 turns** while money was left ($7.58 to $26.39 spent): not checked.
  Then only ENERGY STAR families were searched (the found-model search came on Nov 21); Trane has 185 found families
  due now, so it does not change December.
- **The schedule on 2026-11-29:** "Run all the time" off; the nightly window is 1:00 to 1:05 AM Pacific, so a run
  starts at 09:00 UTC on Nov 30, before the reset, with no money. Tonight's queue starts Bohn, Bosch, Bradford White,
  Briggs & Stratton, Broan, Bryant (6th), ... Carrier (17th): with 8 to 18 brands a night lately, Bryant and Carrier
  would likely take their turns with no money and go to the back on Dec 1, as on Nov 22.
- **"Run all the time" turned back on by the user 2026-11-29 19:53 UTC**, after the deploy (no brand priority, so
  the turn order no longer matters). Run 62 started 19:54 UTC; a minute later it had taken 6 brand turns and made 0
  AI calls (November's money is used up). The run going at 00:00 UTC Dec 1 keeps November for gap-fill and brand
  budgets until it ends (see below): accepted, $0 difference, searches a few hours late.
- **Decided (the user, 2026-11-29): no brand priority.** "I need them all": every brand keeps its turn in the normal
  rotation; the searches are not steered to the brands users ask about.
- **Found, not changed: a run keeps the month it started in for some steps.** `auto._run` fixes `now` at the run's
  start; gap-fill (`gap_fill(now=now)`, its money check and its ai_calls `created_at`), the brand's own budget
  (`month`) and the miss sorting use it, while tagging (`extract_pass`) and the link check read the real clock. So a
  run going at midnight UTC on Dec 1 makes no missing-manual searches and still treats York as over its $5 until it
  ends (a full pass took about 15 hours), while tagging and the link check spend December's money at once. Avoided
  for now by turning "Run all the time" on just after 00:00 UTC Dec 1. Fixed later the same day (see above).
- **Still open:** whether brands named by users but not crawled (ADP, Nordyne, Gibson) should be
  added. (The run's fixed month: fixed later the same day, see above.)

## 2026-11-29 — AI spending review before the Dec 1 reset (prod, read-only), and three fixes

The user asked for a fine-tooth-comb check for anything spending more AI than it should before the cap resets.

- **No leak found since the link-check fix.** From 2026-11-22 06:00: link check 1,152 calls, tagging 3,600, gap-fill 145,
  host check 17, embedding 998, all **0 rejected**; largest answers well under every limit (link check 757 of 1,500,
  tagging 2,726 of 16,000). 1,025 pages were link-checked once, 44 twice (a stored AI answer is reused, `crawl.py:404`).
- **Tagging paid twice:** 668 pages since October, about $0.55. Nearly all on 2026-10-30 (the EXTRACTOR_VERSION 4 bump)
  and 2026-11-09 (the 16,000-token retry); 2 since Nov 10. Not a leak.
- **The price table is right** (claude-api reference, 2026-11-29): Haiku 5.5 $0.10/$0.50, x5 above 100K prompt tokens,
  batch half, web search 1 cent. ai_calls partitions exist through 2028-11.
- **Found: cache reads are booked at full price** (`ai.AnthropicClient._search_reply` and `batch_results` add
  `cache_read_input_tokens` to `input_tokens` on purpose, "never too low"). They are billed at 10%. November: link check
  20.9M cache-read tokens, tagging 40.6M, so **$3.71 of the $50 was never spent** (about 7% of a month's paid work).
- **Found: how Dec 1 will spend the $50.** Waiting: 243 brands never looked up (~$9 at November's 3.6 cents), 22,795
  documents waiting for tagging (~$11 at $0.00048 a request), and the missing-manual search with up to 2,000 searches a
  month (~$25 at 1.24 cents). The search takes 20 per brand turn (`auto.GAP_SEARCHES_PER_RUN`) and nothing else limits it
  before 2,000: on Nov 22 it made 145 in one run and stopped only at the cap. All of it fits in one or two runs, after
  which every paid step stops for the rest of December, as it did from Nov 11 in November. Every brand's priority is 0,
  so the searches go to whichever brands come up next in the rotation (Nov 22: ClimateMaster, Burks, CaptiveAire, Clack,
  Caldera Spas, Bryant, Carrier). Measured before (2026-11-22): 14% of searches led to a manual for the family.
- **Possible, never seen:** a website lookup whose answer is unusable does not set `discovered_at` (`discover.py:137`),
  so the brand is asked again every run (0 of 159 so far). The workers' own lookup (`auto.turn`) and `find_websites` run
  side by side without a lock and could look up one brand twice (0 brands looked up twice so far; pennies).
- **Speed note** (mental_notes.md): `gapfill._holds_text` scans all 1.3 GB of `page_text` per ENERGY STAR family.
- **Built (the user's choice, 2026-11-29), each test watched fail first:**
  - **Cached text at its real price:** `ai.cost(..., cache_read_tokens=)` prices cache reads at
    `ai.CACHE_READ_SHARE` (Haiku 0.1x, Sonnet 0.05x); every step that logs a call passes them (link check, tagging,
    website search, gap-fill, host check, miss check). `tests/test_cached_price.py`, 4 new rows in `test_p3_ai.py`.
    Expect about $3.70 more real work a month. Old ai_calls rows keep their old (higher) cost.
  - **Money kept for tagging:** the nightly missing-manual search leaves `gapfill.TAGGING_RESERVE_USD` ($30) for
    tagging, in step with the time left in the month ($30 on the 1st, $15 mid-month, $0 at the end), so tagging and
    the link check run all month and the searches get what is left over. Breeze-miss searches (`search_family`) are not
    held back: they are Live Camera's own signal, with their own 10 a day. Website lookups still go first (D14).
    Trade-off: fewer searches early in the month. Tests in `test_p5_gapfill.py`.
  - **An unusable website lookup waits a day** (`discover.UNUSABLE_WAIT`, returns `tried_recently`) instead of being
    paid for again every run; `./crawl add` by hand still asks again at once. Tests in `test_p4_discover.py`.
- **Check after Dec 1:** gap-fill searches per day should start low and rise late in the month; tagging should keep
  running past the first days (in November it stopped on Nov 11); the month should end near, not far under, $50.
- **`test_p8_documents.py`'s 5 failures, looked into the same day:** they began with ec37154 (2026-11-21, the
  found-model search; 10 of 10 pass on the commit before it, 5 fail on it). The tests made "coverage" with a spec sheet
  linked to a new non-ENERGY STAR model row, and that row is now a found model with no manual, searched with the
  WANT_MANUAL wording as decided. The ENERGY STAR rule itself still holds. The tests now look only at the ENERGY STAR
  search (`es_searches`); checked that they still fail with the 5-character minimum changed to 4. Not a prod leak:
  the shortest found-model key on prod is 5 characters; 5-character families were 49 of 365 searches (10 found).
- **Gap found by it, fixed (the user, 2026-11-29):** an ENERGY STAR model counted as covered by any document
  (HAS_NO_DOCUMENT_SQL), and the found-model search skipped ENERGY STAR models, so one whose only document is a spec
  sheet or brochure was never searched for its manual. Prod, 3 samples of 300 of the 17,171 ENERGY STAR models: 126
  had a document, 81 of them no install or service manual, so roughly 1,500 models (families not counted: the query
  passes 10 s). Now `gapfill._gap_fill` adds their families to the manual search (WANT_MANUAL, no free text check:
  they have a document), kept to the brand's trades by the listed ENERGY STAR category, because 16,261 of the 17,171
  ENERGY STAR rows have no `trade` (a model gets one only from a document linked to its own row). One-time cost under
  about $19 at 1.24 cents a family, from the money left after the tagging reserve. 3 tests in `test_p5_gapfill.py`;
  `test_models_that_already_have_a_document_...` now says such a model gets the manual search, not a second
  document search.
- **Flaky:** `test_p14_search.py::test_the_words_way_finds_heading_words_through_the_heading_index` reads an EXPLAIN
  plan and passed 2 of 4 runs alone on the same code (it depends on the testing database's statistics).
- **`test_p3_pdf_child.py`'s 3 failures, looked into the same day:** a stale test, not a reader bug. They began with
  bc90ad4 (2026-11-10, the overprint check `pdfchild.overprinted`, which reads `page.chars`; walked back through every
  reader commit: passing on afc2dab, failing from bc90ad4). The test's stand-in page had no `chars`, so the check
  failed (on 2026-11-11 `_overprinted_or_unreadable` turned that into "send the page to pdfium", which the stand-in
  cannot read, hence the later `pypdfium2.raw` error). The stand-in now has `chars = []`, so the real check runs.
  The tests guard the 50,000-character page cut and `page.close()` (a 37 MB manual: 1.6 GB without it, 0.2 GB with
  it), unguarded for 19 days; checked that each fails with its line removed.
- **`test_parse_issues.py`'s failure, looked into the same day:** a stale test. It began with 405b1b6 (2026-11-11,
  passing on bc90ad4), when the reader started dropping a garbled text layer and reading the page with OCR
  (`textextract.garbled`). The test printed its 48 nonsense words on one line that ran off the page, so OCR read 16
  (18 tokens with the title, under `GARBLED_MIN_TOKENS` 30) and nothing was recorded. It now prints them in 8 lines
  that fit, so the page is still garbled after OCR, the case the scan is left for. Passed 6 of 6; checked it fails
  with the once-per-reader-version check (`issue_checks`) removed. Prod: 12 garbled_text issues, all fixed, 0 open.
- **`test_p7_models.py`'s failure, fixed the same day:** it still expected the 4,000-token answer limit (16,000 since
  2026-11-08). It is the only test that pins the limit, which is part of the tagger's version, so it now pins 16,000.
- **Full suite after all of the above: 1,334 passed, 2 failed, both flaky photo uploads**, fixed below.
- **The flaky photo tests, fixed (2026-11-29):** of 150 random `code()` label photos, 21 failed: 12 because OCR read
  the code (often exactly, e.g. 39%) but under `ocrchild.MIN_CONFIDENCE` (40), so it was dropped, and 9 misreads of the
  test font ("3" as "38", "5" as "S", "7JA" as "7ZJA"). The photo tests now print `PHOTO_CODE` (RAXPN4FT7JA, reads
  exactly as PNG and JPEG at about 90; OCR is deterministic per image; safe to fix because the tests roll back and
  "already had" and search read the database). 10 of 10 runs passed; checked they fail with OCR dropping every word.
- **Found while fixing them, not changed (the user's call after a real test):** OCR drops words it scores under 40%,
  and a model number is the word it is least sure of (not an English word). A rule keeping unsure words shaped like
  model numbers (5+ characters, letters and digits) took the test photos from 12 dropped to 0 and 129 right to 134 of
  150, but kept 7 misread numbers for 5 recovered right ones, so wrong numbers would reach tagging. On 20 of the 144
  real photos rejected as "no readable words in it" (downloaded read-only with the user's OK, then deleted), the rule
  changed nothing: 14 gave no words at all even unfiltered and upright, and the 3 looked at were photos of
  technicians working, rightly rejected. Changing `ocrchild.py` also re-OCRs every scanned page (2,990 documents need
  OCR) and rebuilds every document's sections, time not measured. Revisit only if real data-tag photos are seen
  losing their model number. `docchild.read_photo` already turns photos upright (`exif_transpose`).
- **Photo uploads on prod:** 263 of 300 rejected: 144 "no readable words in it" (2026-11-06; the sample above says
  mostly photos with no text, rightly rejected) and 119 on 2026-11-08 with no reason. **The 119 were rejected on
  purpose, explained the same day:** the user's partner uploaded one book as 119 page photos (ids 801-919, all within
  34 s at 18:18 UTC) together with the same book merged as "Fujitsu H-Series Workbook (OCR).pdf" (upload 800). Each
  photo would have become its own one-page document, so the user set them to 'rejected' in DBeaver as `eq_runtime`
  before any run took them (HVACApp session 91d919b2, 2026-11-08 19:47-20:12 UTC; the admin audit log shows only the
  120 `equipment_upload_added`). No reason was set. Lesson: an upload 'rejected' with no reason and no `processed_at`
  was changed by hand, not by the crawler (`uploads.py:64` always sets both).
- **The workbook PDF (upload 800) is not live yet:** added 2026-11-14 (230 pages, all with text, active brand 141),
  but its page is still `extraction_status = 'waiting'` because the AI cap ran out on Nov 11, so no doc_type and no
  sections. Check after Dec 1 that it was tagged and has live sections.
- **The inbox's 30-day expiry was never applied, and would not have deleted anything as written (looked into the same
  day).** The crawler cannot delete (`library.read_inbox`: "the bucket's lifecycle rule clears inbox/"); the spec
  listed "the inbox lifecycle rule (`aws/`)" as the user's to apply on 2026-10-30, and only the AWS user was done
  (`get-bucket-lifecycle-configuration`: none). The bucket has **versioning enabled**, so `Expiration` alone only adds a
  delete marker and keeps the file as a noncurrent version (AWS docs, read 2026-11-29). `aws/inbox-lifecycle.json` now
  adds `NoncurrentVersionExpiration` (1 day) and a second rule for expired delete markers (it cannot share a rule with
  `Days`). Prod inbox on 2026-11-29: 912 files, 5.08 GB (~12 cents a month), none 30 days old yet (oldest 2026-10-31,
  nothing uploaded since 11-08). 636 (4.41 GB) are added uploads whose original is in the library (25 of 25 sampled
  found); 267 rejected ones exist only here: the 144 photos of technicians, the 119 book pages, 2 empty, and "Bid
  Drawings 25.MWB008-DG.pdf" twice (open parse issue: after expiry it asks for the file again); 9 are local test
  leftovers with no prod row. **Applied by the user 2026-11-29**; read back with `get-bucket-lifecycle-configuration`
  (claude-ro): both rules, both `inbox/` only, identical to the repo file. How: the S3 console saved rule 1 but
  refused rule 2 ("At least one transition or expiration action needs to be defined", even with the delete-marker
  action ticked), and one long pasted CloudShell line was broken by the copy. What worked: CloudShell, short lines
  building `rules.json` from shell variables (each under 60 characters), then
  `aws s3api put-bucket-lifecycle-configuration ... file://rules.json`. **Check after:** around 2026-12-02 the two
  2026-10-31 inbox files should be gone, and around 2026-12-08/10 the Nov 6-8 batches (30 days + 1 for the
  noncurrent version; S3 runs lifecycle about once a day).

## 2026-11-23 — LIVE_CAMERA_CIRCLE.md phase 7: owner's manuals

D15 in the spec. Tech Support users need the owner's ("Use & Care") manual, and gap-fill only asked for install and
service manuals.

- **Found on prod (claude_ro, 2026-11-22):** 1,047 not-hidden documents have owner-style titles (`store.OWNER_TITLE_RE`).
  999 of them are tagged install_manual (619) or service_manual (380). 167 of the 1,047 are also for the installer
  ("Owner's Manual & Installation Instructions", `INSTALLER_TITLE_RE`), and 880 are owner-only. So 574 model families
  counted as "has a manual" only through an owner-only manual. The tech's install manual was never searched for them.
- **Changed (the user, 2026-11-22: "stop counting owner-only manuals"):** `HAS_NO_MANUAL_SQL` skips an owner-only title.
  `WANT_MANUAL` now asks for install, service or owner's (use and care) manuals in the same single search, at no extra cost.
  - No new doc_type and no re-tagging. A new type would bump `EXTRACTOR_VERSION` and send all 33,784 documents back
    for paid tagging.
  - Expect about 574 one-time searches, about $6.60 at $2.29 per 200, inside the 2,000-a-month and $50 caps.
- **Tests:** `tests/test_p5_gapfill.py`, 13 new cases (7 owner-only titles, 5 that still count, and the query words).
  The 8 that test the change failed before it, and all 41 in the file pass after.
- **Still open:** the Breeze-miss search (`search_family`) still asks for "spec sheet or installation manual". After
  Dec 1, check the gap-fill searches on the newly counted families. Only real runs can show whether the wider words
  bring back owner's manuals without losing install manuals.

## 2026-11-22 — LIVE_CAMERA_CIRCLE.md phase 6: brands from misses, websites looked up first

The goal above the theme is now the circle that ends at Live Camera (see CLAUDE.md). The spec is in HVACApp
`Obsidian Tracforce/LIVE_CAMERA_CIRCLE.md`, D13 and D14.

- **Found:** 246 of 406 prod brands were never looked up. Website finding last ran 2026-11-11, because the $50 cap ran
  out and it only happens at a brand's own turn.
- **Found:** the 90-day redo (`discover.REDO_AFTER`) never ran from the nightly run. `auto.py` only calls discovery
  for brands never looked up; the redo ran only with `./crawl discover` by hand.
- **Built — website finding goes first** (`control.find_websites`, first step of `auto.start_of_run`, beside the
  workers as decided 2026-11-07). The order is: (1) brands added from Breeze misses, (2) never looked up, (3) due their
  90-day redo. It stops at the cap or the window, skips brands over their own monthly budget, and still never asks
  about a brand with a typed start page and no lookup (P19).
  - Measured: ~25 s a lookup on Nov 11, so prod's 246 take ~1.7 h and ~$9. The workers spent ~$2.30 in run 52's first
    2 hours, so it fits well inside the $50.
  - `tests/test_find_websites.py`: the order test was shown to fail with the order broken.
- **Built — brands from misses:**
  - `misses.close_brands`: tested against the 406 prod names. 18 of 18 misheard names came out close or exact; real
    brands we lack came out not close.
  - Nothing close → `add_brand(..., added_by='breeze miss')`, kind `brand_added`, looked up first next run.
  - Close → kind `close_brand`, with every close brand, nearest spelling first, for the user on the admin Breeze
    misses tab.
  - No letters, or over 60 characters → `uncovered_brand` as before.
  - `crawl_brand` now also matches a name written another way ("QUILLMAR, Inc." = Quillmar), which only worked
    before if a manufacturer alias existed.
  - Migration `0041_miss_brand_kinds.sql` (CHECK swap).
- **Still open:** prod has 2 test brands from `e2e-superadmin@example.com` among the 246; they'll be looked up too.
  Nothing removes them.

## 2026-11-21

Built and tested locally unless marked deployed; all go out with `./deploy.sh`.

- **Link check cut off and thrown away.** 60 links per call overran the 1,500-token answer on 28,131 of 32,738
  November calls; $29.46 of the $50 cap bought nothing and the same 5,145 pages were asked about 5.5 times each.
  Now 20 links per call and a few-word reason (`linkcheck.py`). Check after deploy: `rejected` share for
  `link_check` should be near 0.
- **Help-center reader.** support.trane.com answered 403 on all 2,494 article pages, while its robots.txt allows them
  and its help-center (Zendesk) API answered 200 with full text. `/hc/<locale>/articles/<id>` pages are now read
  through `/api/v2/help_center/<locale>/articles/<id>.json` and kept under the article's own address, falling back
  to the page (`zendesk.py`, `Fetcher.fetch`). Open: whether Trane allows the prod server's address, and whether its
  `/hc/article_attachments/` PDFs are blocked too. Speed idea (not built): the list endpoint gives 100 articles per
  request.
- **Missing-manual search widened.** It only hunted ENERGY STAR models; 31,365 of 42,077 models found in our own
  documents had only spec sheets, parts lists or brochures. It now also searches those (asking for the install or
  service manual), and its limit is 2,000 searches a month instead of 200 (about a penny each). 13,876 new families,
  8,241 HVAC (`gapfill.py`, `store.HAS_NO_MANUAL_SQL`).
- **Website search redo.** Every 90 days instead of 180; a redo names the known sites, asks only for new ones and
  allows 2 web searches instead of 8 (measured: 2-search calls cost 2.28 cents vs 3.63 average) (`discover.py`).
  Open: whether 2 searches find enough — the first redos land late January 2027.
- **PDFs one step past the depth limit are fetched.** 10,343 PDF links sat as `beyond_depth` (8,014 of 9,947 start
  pages are depth 1). A PDF is a dead end and skips the link check (`crawl.py` `_children`).
- **Site-search pages that can never load.** 214 were forbidden by robots.txt (Lennox `Disallow: /*?q=`, Haier
  `Disallow: /search`) and 210 LG China ones answered with data. Such searches are no longer queued and the saved
  ones are stopped (`coverage.site_search`).
- **Embedding has its own $5 a month**, outside the $50 cap (the user's call). 48,201 sections waited on about 40
  cents of embedding (`embed.py`, `ai.monthly_spend` leaves out `embed`).
- **Tagging set-aside made realistic.** It reserved 16,000 output tokens at full price; prod answers are 109 median,
  720 at the 99th percentile, 6,156 max. Now the batch price of 2,000 tokens (`extract.RESERVE_OUTPUT_TOKENS`). A rare
  longer answer can pass the cap by a fraction of a cent.
- **Redirected files rechecked with their ETag** at the final address; 1,314 redirected PDFs were downloaded whole
  every 30 days (`fetch.py`).
- **Sitemaps** are asked for only when due (not every night) and read in full when unchanged, so an unchanged index
  still leads to its sitemaps (`sitemaps.py`). Open: the 5,000-address cap is still applied before the folder filter.
- **Manuals with no model numbers** get their own brand's known model numbers printed in their text, no AI, rechecked
  every 30 days (`known_models.py`, migration 0040). 840 of 2,638 manuals over 20 pages had none; in a sample of 40,
  25 printed a known number in the text the AI was sent. Trade-off: a manual that only mentions a model it fits gets
  linked to it.
- **Links to the brand's own start pages** skip the link check (653 such checks so far) (`crawl.py`).
- **robots.txt redirect path.** After a redirect the crawler asked for `/robots.txt` again, looped, and refused the
  whole site (Danby, 209 pages waiting; Franklin Water). It now follows the redirect's real path, up to 5 redirects
  (`Fetcher._fetch_robots`).

- **robots.txt redirects to a site not approved are followed** (the user's call), only to read the rules (RFC 9309).
  The other site is **not** approved or crawled by this; a refused host (AHRI) is never asked (`Fetcher._fetch_robots`,
  tests in `test_p2_review_fixes.py`). Fujitsu General (→ `www.airstagehvac.com`) and Nortek (→
  `literature.nordyne.com`) had their whole sites refused before.

- **Drawings, 3D models and archives are skipped by file ending** before any request or link check (`.zip`, `.gz`,
  `.dwg`, `.dxf`, `.rfa`, `.rvt`, `.sat`, `.ifc`, `.step`/`.stp`, `.igs`, `.skp`, `.edz`, `.rtf` and more), including
  links the link check had already said yes to (`rules._NOT_DOCUMENTS`, `crawl.py`). Of 3,882 `bad_content_type`
  failures, 1,356 were .zip, 487 .dwg, 341 .rtf, 198 .rfa. Spreadsheets and Word files are deliberately not on the
  list.

- **Spreadsheets and Word files on brand sites are read and tagged like PDFs.** 479 `.xlsx` and 339 `.docx` downloads
  were thrown away as `bad_content_type`, though `filereaders.py` reads both for uploads. Taken by their declared type,
  or as octet-stream at an address with the ending, and the body must be a zip; price lists are left out as for
  uploads; originals are stored as .xlsx/.docx (`fetch.OFFICE_TYPES`, `crawl._office`, `library.EXTENSIONS`, tagging
  filter in `extract.py`; tests in `test_crawled_office.py`).
- **Bug from the embedding change, fixed:** removing `embed.DEFAULT_CAP_USD` broke `crawler/search.py`'s import, so the
  nightly Breeze-miss step (`misses.py`) and `./crawl ask`/`eval` failed to load. Breeze itself was not affected (it
  searches with HVACApp's own `EquipmentKnowledgeSearch.sql`). `search.py` now has its own default. Lesson: after
  removing a name, import every module (`python -c "import pkgutil, importlib, crawler; ..."`) and run the tests of
  every file that imported it, not only the changed file's tests.

- **77 waiting sites approved by the user** on prod with `./crawl ok <host>` (no `--brand`: approves the host for
  every brand that found it), confirmed by a read-only query: 77 approved, 0 of them still waiting. Among them
  `files.hvacnavigator.com` (York, Coleman), `www.meppi.com` (Mitsubishi Electric), `literature.nortekhvac.com`.
  **27 were left waiting on purpose**: stores, distributors and dealer sites (Lowe's, Home Depot's image server,
  Wesco, `asdealernet.com`, `resource.ecmdi.com` and more), Dropbox, Scribd, `shareddocs.com`, and shared hosting that
  serves thousands of companies (`s3.amazonaws.com`, `cdn.prod.website-files.com`, HubSpot's file server, Adobe's
  scene7), in line with `hostjudge.BLOCKLIST`. Lesson for pasting long commands into the server: the terminal wraps
  long lines and indents pasted lines, which breaks a `for` loop and a heredoc; one short `./crawl ok <host>` per line
  works.
- **Fujitsu's site moved to `www.airstagehvac.com`** (product pages answer 308 to the same path there). The user added
  `https://www.airstagehvac.com/us/` for brand Fujitsu on the Hosts tab; the next run's sync makes it a start page and
  approves the site (`control.take_start_pages`). Check after the next run that Fujitsu pages and PDFs come in.

- **Sister-brand models linked across brands** (`known_models.link_sister_brand_models`, nightly). A model a sister
  brand also sells, by the exact same model key of 8+ characters, is linked to the manual under that brand too, and
  the brand is added to the manual's `document_brands`. Why it mattered for Live Camera: Breeze, asked about a Payne
  unit, looked for documents filed under Payne only (`modelDocuments` and `brandDocuments` in HVACApp's
  `EquipmentKnowledgeSearch.php`), missed the Bryant manual that prints the number, and marked it down as another
  brand's (`FOREIGN_CODE`) when the whole-library search found it. On prod: 315 ENERGY STAR models looked uncovered
  this way; with 8+ characters every brand pair was a real family (Rheem/Ruud/Friedrich, Carrier/Bryant/Payne/Midea
  and the ICP brands, Trane/American Standard, York/Johnson Controls/Coleman/Luxaire, Nortek's brands, Bradford
  White/Laars), 2,487 links over 307 manuals and 1,052 models. Data only: no Breeze change needed.

### Overnight batch (2026-11-21, the user asleep; each cause checked on prod first, each test watched fail)

- **Tagging batches are capped per pass** at 5,000 requests or about 150 MB of text (`extract.MAX_BATCH_REQUESTS`,
  `MAX_BATCH_BYTES`); the Batch API takes up to 100,000 requests or 256 MB. Urgent because of the set-aside fix: with
  realistic set-asides, $50 would admit all 17,238 waiting documents (about 650 MB) in one batch on Dec 1, and the
  send would fail every pass.
- **A failed send now saves its reset** (`extract.py`): the nightly step rolls back after a failure, which kept the
  "submitting" mark saved just before the send. Those documents were never tagged and their set-aside counted against
  the cap forever. Confirmed by a test that saw all 3 documents still "submitting" at the last save; prod had 0 at
  the time.
- **No tokens counted when the money can't cover a document:** a low price guess (5 characters a token) is checked
  first; counting is a network call per document and ran for every waiting document even with nothing left.
- **One page too big for a request is cut at line ends** into pieces (`extract._cut`) instead of the whole document
  being skipped (a big spreadsheet's sheet is one page).
- **Sitemap limit counts matches:** the 5,000 limit now counts addresses under a start section, not the sitemap's
  first 5,000 (`sitemaps.take`); an index still reads at most 5,000 sitemaps.
- **PDFs with no text are read again nightly:** up to 20 a night, least recently tried first
  (`documents.reread_unread`); `reread` had only run by hand.
- **Short sister-brand numbers (6-7 characters)** are linked only between brands proven a family by 5+ links of 8+
  characters (`known_models.FAMILY_PROOF`). On prod the short matches inside proven families were Ruud/Rheem,
  Carrier/Bryant, Trane/American Standard, Daikin/Goodman; outside were chance pairs like Bosch/Bryant.
- **The 52 never-loaded start pages on approved sites needed no code:** they sat on sites approved only tonight
  (Dunham-Bush, Krack, Hussmann, CaptiveAire) or on Fujitsu (robots redirect, fixed).
- **Nortek's literature site moved** to `literature.nordyne.com` (every page and robots.txt answer 301 there; checked
  with the honest name). Brands using the old address: Nortek and Mammoth. Needs the user's approval (below).
- **Found the run switched off:** "Run all the time" is off (`control.settings.run_nonstop = f`, changed 04:58 UTC
  when the crawler was stopped to deploy) and the window is 1:00-1:05 AM Pacific. Nothing has run since the deploy
  (last run ended 05:07 UTC). Migration 0040 is on prod, so the deploy went through.

### Still open from 2026-11-21

- **Turn "Run all the time" back on** (cog on the /admin crawler page), or nothing new runs.
- **Approve Nortek's new literature site:** `./crawl ok literature.nordyne.com --brand "Nortek"` and the same with
  `--brand "Mammoth"`.
- **Old Word and Excel files** need new packages in the image: `xlrd` (pip) for .xls, `catdoc` or `antiword` (apt) for
  .doc. Not added overnight; 181 .doc and 120 .xls on prod.
- **Help-center articles one at a time:** Trane's 2,470 articles take about 7 hours of Trane's host time at the
  10-second gap, again on every 30-day recheck, and a brand's turn is 3 hours, so they crowd out Trane's other pages
  for about three nights a month. The list endpoint gives 100 per request (about 25 requests). Not built: it needs the
  list's articles saved as pages outside the normal fetch, too much to do unattended.
- **Any edit to `textextract.py` rebuilds every document's sections** (its file hash is in `build_version`). Left
  alone: it is how reader fixes reach every document, and changing how the version is worked out would itself cause
  one full rebuild. A trade-off for the user.
- **After the next runs** (needs "Run all the time" back on): check the Fujitsu/AirStage page went from `waiting` to
  crawled (`control.start_page_status`), Trane articles arrive through the help-center API (1 fetched, 2,494 failed
  on 2026-11-22 06:54 UTC), and the 48,201 unembedded sections got vectors. (Link check and tagging ran again
  on 2026-11-22, see the after-deploy check below.)
- Model numbers shorter than 6 characters shared by two brands are never linked across brands.
- Eaton and Baldor time out even from a desktop with the crawler's honest name: bot blocking, nothing honest to fix.
- `www.www.nortekair.com` and `www.www.lennoxpros.com` are typo hosts from discovery.
- **`tests/test_p14_search.py::test_a_search_inside_some_manuals_measures_every_distance_instead_of_walking_the_vector_index`
  is flaky:** it failed twice on 2026-11-21 (the plan had no `section_vectors_te3s_1536_hnsw`) and passed in a later
  run with no change to search. It reads the testing database's query plan, which depends on what that database holds
  at the time. Do not read a failure of it as a broken search without running it again.

### After-deploy check, 2026-11-22 08:53 UTC (prod, read-only)

- **Run 52 started 06:58 UTC and was still running** at 08:53 (`crawl.runs`), so its report and `needs_you` weren't
  written yet; the results below are read from the data. In two hours it fetched 1,611 pages across 9 brands
  (C.H.I. to Carrier, alphabetical); Fujitsu and Trane hadn't had their turn yet.
- **The AI work started again before Dec 1.** Leaving embedding out of the $50 cap dropped the counted spend from
  $50+ to $46.77, so the capped steps ran until the cap: $47.94 by 08:53. This is a side effect of the embedding
  change, not a bug: the $50 still holds.
- **Link check fixed:** 180 calls this run, 0 rejected (was 28,131 of 32,738).
- **Tagging under the new limits:** one batch of 940 requests, $0.41, largest answer 991 tokens, 0 rejected.
- **Embedding:** unembedded live sections went from 48,201 to 6,044 (of 298,576). 763 embedding calls this run
  ($0.50); November embedding spend is $3.80 of its own $5, so roughly $1.20 is left for the remaining 6,044.
- **Free model links:** `link_known_models` checked 2,206 manuals and gave 454 of them their own brand's models
  (2,677 links). The sister-brand step made 3,229 links under other brands on 467 manuals. Another 3,560 own-brand
  links on manuals that already had models arrived this run, most likely from the sister-brand step linking a key
  back to the document's own brand (a guess, not checked).
- **Crawled Word files are kept:** 10 new .docx documents this run (15 total); no new .xlsx yet.
- **Reread:** 77 PDFs still have no text. Reread can't be told apart from other updates in `documents.updated_at`;
  the run report's count will show it.
- **AirStage (Fujitsu):** the start page went from `waiting` to `crawling` (start URL made 06:58), but 0 pages
  fetched so far, because Fujitsu hadn't had its turn yet.
- **Trane help center:** still 1 fetched, 2,494 failed (all `http_403`), none tried this run. Retries are due between
  2026-11-22 02:12 and 2026-11-29 02:11 UTC, when Trane's turn comes.
- **Check again after run 52 ends:** the report's `needs_you` and reread count, AirStage pages, Trane pages fetched
  through the API.

**16:01 UTC the same day:** run 52 was still running after 9 hours. It had fetched 6,287 pages across 49 brands and
made 2,916 new documents. The capped spend reached exactly $50.00, so link check and tagging stop until Dec 1. This
run: link check 1,152 calls, 0 rejected; tagging 3,600 batch requests, $1.27, 0 rejected; gap-fill 145 searches, $1.79.
AirStage is `crawled` (12:52 UTC): 137 pages fetched, 0 failed this run, 0 PDFs. 80 are past the depth limit and 13
wait for the link check, which is now capped. Trane is not reached yet: 0 pages this run, and its help center is
still 1 fetched / 2,494 failed. Unembedded sections rose to 13,439 of 305,790 because new sections were built. They
get embedded at the end of the run, from the $1.20 left of the embedding $5.

### The missing-manual search rarely ends in a manual (prod, 2026-11-22)

Of 365 gap-fill searches (2026-10-31 to 11-22), 115 returned at least one link. For 18 of those, an install or
service manual naming a model in that family (first 6 characters of the key) arrived afterwards. Of the 50 with links
from before Nov 8, which had the most time to be crawled, 7 did (14%). Gap-fill start pages: 1,048 active (909
fetched, 27 of them PDFs), 411 stopped (none fetched). For the motto, this is the weakest link between a Breeze miss and
a fix: most searches buy nothing. Worth finding out why: wrong pages, pages that only lead to PDFs that are never
reached, or manuals that arrive but aren't tied to the family because tagging was capped after Nov 11. Also, a sorted
miss is never looked at again (`misses.py`), so nothing notices when a later crawl answers it.
