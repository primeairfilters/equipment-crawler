-- The Settings window's "All stop" switch (user 2026-12-26: "create an all stop for the crawler so I can set it so it
-- doesn't run at all"). On: no run starts, on its times or with "Run all the time", and one that is going stops. The other
-- settings keep their values for when it is turned off again. Off by default. Additive: one column.
ALTER TABLE control.settings ADD COLUMN IF NOT EXISTS all_stop boolean NOT NULL DEFAULT false;

GRANT UPDATE (all_stop) ON control.settings TO eq_admin;
