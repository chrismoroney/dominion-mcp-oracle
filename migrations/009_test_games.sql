-- Records which games are tests, so that statistics can leave them out.
-- Run once, after 008, from the project root, before restarting the updated MCP server. This
-- uses the database in .env and ignores any DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/009_test_games.sql
-- Everything runs in one transaction: if any step fails, nothing changes.
BEGIN;

-- Existing games are all saved as not tests. Mark the ones that are with set_test_game.
ALTER TABLE games ADD COLUMN is_test BOOLEAN NOT NULL DEFAULT FALSE;

COMMIT;
