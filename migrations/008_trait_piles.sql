-- Records which Kingdom pile each Plunder Trait is on.
-- Run once, after 007, from the project root, before restarting the updated MCP server. This
-- uses the database in .env and ignores any DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/008_trait_piles.sql
-- Everything runs in one transaction: if any step fails, nothing changes.
BEGIN;

-- Set on the Trait's own row: the card whose pile it is on. NULL for every other card, and for a
-- Trait whose pile was not recorded. Existing rows stay NULL.
ALTER TABLE gamekingdomcards
    ADD COLUMN trait_pile_card_id VARCHAR(20) REFERENCES cards(card_id);

COMMIT;
