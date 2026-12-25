-- Records, optionally, where a card ended up, such as a card gained straight to hand.
-- Run once, after 003, from the project root, before restarting the updated MCP server. This
-- uses the database in .env and ignores any DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/004_card_destination.sql
-- Everything runs in one transaction: if any step fails, nothing changes.
BEGIN;

-- NULL means it was not recorded. Existing events stay NULL.
ALTER TABLE gameevents
    ADD COLUMN to_zone VARCHAR(20)
        CHECK (to_zone IN ('HAND', 'DECK_TOP', 'DECK_BOTTOM', 'DISCARD', 'IN_PLAY', 'SET_ASIDE'));

COMMIT;
