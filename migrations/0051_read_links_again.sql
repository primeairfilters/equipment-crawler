-- Links are read in more places since 2026-12-27 (crawler/crawl.py extract_links: onclick, data-*, frames; rules.is_pdf_link:
-- scene7 content). A page the site calls unchanged (304) comes with no body to read them from, so the web pages' ETag and
-- date are forgotten once: each is read in full at its next check (108,880 on prod). They are saved again from that answer.
UPDATE crawl.pages SET etag = NULL, last_modified = NULL
WHERE NOT is_pdf AND content_type LIKE 'text/html%' AND (etag IS NOT NULL OR last_modified IS NOT NULL);

-- The four brands found with 0 manuals because of it are read at their next turn, not up to 30 days later (about 1,240 pages).
UPDATE crawl.pages p SET next_check_at = now() AT TIME ZONE 'UTC'
FROM crawl.brands b
WHERE b.id = p.brand_id AND b.name IN ('Avanti', 'Blue Star Power Systems', 'Concord', 'Caterpillar')
  AND NOT p.is_pdf AND p.fetch_state = 'fetched' AND p.content_type LIKE 'text/html%';
