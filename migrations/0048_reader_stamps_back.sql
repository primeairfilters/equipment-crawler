-- Run 89 (2026-12-27) went out with a newer pypdfium2 by accident, so its closing scan stamped 140,756 documents and
-- 2,011 open problems with that reader's version. The library is pinned back to the one before; without this the next
-- run would check every document's stored text and read about 2,000 PDFs again to say the same. Only the stamps change:
-- the scan judges stored text, which that run left as it was but for a few dozen PDFs.
UPDATE crawl.issue_checks SET version = '5dcd69aa1302' WHERE version = '82ffb85d5843';
UPDATE crawl.parse_issues SET seen_version = '5dcd69aa1302' WHERE seen_version = '82ffb85d5843' AND kind <> 'unreadable';
