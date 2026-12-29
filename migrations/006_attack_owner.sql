-- Records, optionally, whose Corsair or Blockade hurt a player on that player's own turn.
-- Run once, after 005, from the project root, before restarting the updated MCP server. This
-- uses the database in .env and ignores any DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/006_attack_owner.sql
-- Everything runs in one transaction: if any step fails, nothing changes.
BEGIN;

-- The owner of cause_card_id. NULL means it was not recorded. Existing events stay NULL.
ALTER TABLE gameevents
    ADD COLUMN cause_player_id VARCHAR(20) REFERENCES players(player_id);

COMMIT;
