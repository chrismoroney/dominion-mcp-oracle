-- Records, optionally, where a card came from and which card caused an event.
-- Run once, from the project root, before restarting the updated MCP server. This uses the
-- database in .env and ignores any DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/003_card_origins.sql
-- Everything runs in one transaction: if any step fails, nothing changes.
BEGIN;

-- NON_SUPPLY is a pile outside the Supply, such as Loot.
-- NULL in either column means it was not recorded. Existing events stay NULL.
ALTER TABLE gameevents
    ADD COLUMN from_zone VARCHAR(20)
        CHECK (from_zone IN ('HAND', 'DECK', 'DISCARD', 'IN_PLAY', 'SUPPLY', 'NON_SUPPLY', 'TRASH', 'SET_ASIDE')),
    ADD COLUMN cause_card_id VARCHAR(20) REFERENCES cards(card_id);

COMMIT;
