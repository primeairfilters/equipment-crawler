-- 2026-11-29: gap-fill's free check ("is this family already in our page text?") reads all of crawl.page_text (1.3 GB on
-- prod, no index; one check for a family that is not there passed 10 s). A family found in our text was checked again on
-- every brand turn. It is now remembered here, and looked at again after gapfill.HELD_RECHECK. A new table only.
CREATE TABLE IF NOT EXISTS crawl.gapfill_held_text (
  brand_id integer NOT NULL REFERENCES crawl.brands (id),
  family text COLLATE "C" NOT NULL,
  checked_at timestamp NOT NULL,
  PRIMARY KEY (brand_id, family)
);
GRANT SELECT, INSERT, UPDATE ON crawl.gapfill_held_text TO eq_runtime;
