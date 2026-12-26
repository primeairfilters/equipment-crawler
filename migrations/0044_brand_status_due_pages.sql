-- The admin page's Brands tab (control.brand_status) works out each brand's crawl_state. Its "crawling" test asks for
-- any page that is queued OR due for a recheck; only the queued half could use an index (pages_fetch_state), so for
-- every brand with nothing queued it read all of that brand's pages: over 10 s of the tab's load on prod (403 brands,
-- 847,078 pages, 2026-12-23), long enough that the tab showed "Could not reach the crawler database." This index lets
-- the due half be looked up too, so the planner checks both halves by index. Additive: the view is not changed.
CREATE INDEX IF NOT EXISTS pages_brand_due ON crawl.pages (brand_id, next_check_at)
  WHERE fetch_state IN ('fetched', 'failed');
