-- A brand's documents by model (coverage, gap-fill, sister brands) had no index to start from: document_models was read
-- whole for one brand, and gap-fill hashed every brand's documents in shared memory (31 MB of the 64 MB, three queries
-- a turn, five workers), so 3-18 brands a run failed with "could not resize shared memory segment" (prod, 2026-12-17 to
-- 26). A covering key is at least 5 characters and starts the model's own key, so both share their first 5.
-- 25 MB for 534,000 links in the local test. Additive.
CREATE INDEX IF NOT EXISTS document_models_maker_start
  ON kb.document_models (manufacturer_id, left(model_key, 5), model_key, document_id);
