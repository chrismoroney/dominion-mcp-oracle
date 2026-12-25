-- Records whether each game includes Platinum and Colony, which are always used together.
-- Run once, from the project root, before restarting the updated MCP server. This uses the
-- database in .env and ignores any DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/002_platinum_colony.sql
-- Everything runs in one transaction: if any step fails, nothing changes.
BEGIN;

-- NULL means it was not recorded (games from before this migration).
ALTER TABLE games ADD COLUMN uses_platinum_colony BOOLEAN;

-- Games where either card was recorded must have included both. The rest stay unknown.
UPDATE games SET uses_platinum_colony = TRUE
WHERE game_id IN (
    SELECT e.game_id FROM gameevents e JOIN cards c ON c.card_id = e.card_id
    WHERE c.name IN ('Platinum', 'Colony')
);

COMMIT;
