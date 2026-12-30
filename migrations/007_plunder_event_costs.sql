-- Corrects the cost of two Plunder Events, which were stored as 3 instead of 4.
-- Run once, after 006, from the project root. This uses the database in .env and ignores any
-- DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/007_plunder_event_costs.sql
-- No tool uses these costs yet, so the server works the same before and after it.
BEGIN;

UPDATE cards SET cost_coin = 4
WHERE expansion = 'Plunder' AND name IN ('Journey', 'Maelstrom') AND cost_coin = 3;

COMMIT;
