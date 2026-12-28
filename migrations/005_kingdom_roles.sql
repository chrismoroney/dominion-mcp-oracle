-- Records which Kingdom cards were not ordinary starting piles: the card set aside for
-- Riverboat, and the ten piles set up when the Divine Wind Prophecy happens.
-- Run once, after 004, from the project root, before restarting the updated MCP server. This
-- uses the database in .env and ignores any DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/005_kingdom_roles.sql
-- Everything runs in one transaction: if any step fails, nothing changes.
BEGIN;

-- NULL means the card was there from the start as usual. Existing rows stay NULL.
ALTER TABLE gamekingdomcards
    ADD COLUMN role VARCHAR(20)
        CHECK (role IN ('RIVERBOAT', 'DIVINE_WIND'));

COMMIT;
