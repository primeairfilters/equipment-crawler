-- The admin page's Brands tab status, worked out cheaply (2026-12-26). control.brand_status's crawl_state looks for
-- any active start address with no page row: 40,969 lookups into crawl.pages on every load, 8.8 s on prod (403 brands,
-- 887,736 pages). Those addresses were almost all refused, not unvisited: a refused fetch wrote no row (fixed in
-- crawler/crawl.py the same day; a refused address now keeps a 'refused' row). So this view asks only whether a start
-- address was added since the brand's last turn began; queued and due pages are looked up by index (pages_fetch_state,
-- pages_brand_due). The other states read as brand_status says them. Additive: a new view and an index; brand_status
-- is not changed.
CREATE INDEX IF NOT EXISTS start_urls_brand_created ON crawl.start_urls (brand_id, created_at) WHERE status = 'active';

CREATE VIEW control.brand_crawl_state AS
SELECT c.id,
       CASE WHEN c.state <> 'active' THEN c.state
            WHEN b.id IS NULL THEN 'waiting'
            WHEN b.discovered_at IS NULL AND NOT EXISTS (SELECT 1 FROM crawl.start_urls s WHERE s.brand_id = b.id)
                 THEN 'discovering'
            WHEN EXISTS (SELECT 1 FROM crawl.start_urls s WHERE s.brand_id = b.id AND s.status = 'active'
                         AND s.created_at >= COALESCE((SELECT max(t.started_at) FROM crawl.brand_turns t
                                                       WHERE t.brand_id = b.id), '-infinity'))
              OR EXISTS (SELECT 1 FROM crawl.pages p WHERE p.brand_id = b.id AND p.fetch_state = 'queued')
              OR EXISTS (SELECT 1 FROM crawl.pages p WHERE p.brand_id = b.id AND p.fetch_state IN ('fetched', 'failed')
                         AND p.next_check_at <= (now() AT TIME ZONE 'UTC'))
                 THEN 'crawling'
            ELSE 'current' END AS crawl_state
FROM control.brands c
LEFT JOIN crawl.brands b ON b.id = c.crawl_brand_id;

GRANT SELECT ON control.brand_crawl_state TO eq_runtime, eq_admin;
