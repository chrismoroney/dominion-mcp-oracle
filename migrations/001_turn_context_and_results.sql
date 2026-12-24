-- Records whose turn it was, seat order, extra turns and tiebreak turn counts, and adds
-- basic integrity rules. Run once, from the project root, before restarting the updated MCP
-- server. This uses the database in .env and ignores any DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/001_turn_context_and_results.sql
-- Everything runs in one transaction: if any step fails, nothing changes.
BEGIN;

-- Whose turn an event happened on. player_id stays the player the event happened to, so a
-- Curse gained from Dad's Witch has player_id = Chris, active_player_id = Dad.
-- NULL means it was not recorded (rows from before this migration).
ALTER TABLE gameevents
    ADD COLUMN active_player_id VARCHAR(20) REFERENCES players(player_id),
    ADD COLUMN extra_turn INTEGER NOT NULL DEFAULT 0 CHECK (extra_turn >= 0);

-- 0 is the normal turn; 1 is the first extra turn taken right after it, and so on.
ALTER TABLE turnstartinghands
    ADD COLUMN extra_turn INTEGER NOT NULL DEFAULT 0 CHECK (extra_turn >= 0);
ALTER TABLE turnstartinghands
    DROP CONSTRAINT turnstartinghands_pkey,
    ADD PRIMARY KEY (game_id, player_id, turn_number, extra_turn, card_id);

-- turns_taken excludes extra turns. It is only filled when reported, normally to settle a tie.
ALTER TABLE gameplayers
    ADD COLUMN seat_order INTEGER CHECK (seat_order >= 1),
    ADD COLUMN turns_taken INTEGER CHECK (turns_taken >= 0),
    ADD UNIQUE (game_id, seat_order),
    ALTER COLUMN score DROP DEFAULT;  -- was 3, so unfinished games looked scored

-- Integrity rules. These catch broken rows, not illegal Dominion moves.
UPDATE gameevents SET action_type = UPPER(action_type) WHERE action_type <> UPPER(action_type);
ALTER TABLE gameevents
    ALTER COLUMN game_id SET NOT NULL,
    ALTER COLUMN player_id SET NOT NULL,
    ALTER COLUMN turn_number SET NOT NULL,
    ALTER COLUMN action_type SET NOT NULL,
    ALTER COLUMN quantity SET NOT NULL,
    ADD FOREIGN KEY (card_id) REFERENCES cards(card_id),
    ADD CHECK (turn_number >= 1),
    ADD CHECK (quantity >= 0),
    ADD CHECK (action_type = UPPER(action_type));

ALTER TABLE finaldeckcomposition
    ALTER COLUMN count SET NOT NULL,
    ADD CHECK (count >= 1),
    ADD PRIMARY KEY (game_id, player_id, card_id),
    ADD FOREIGN KEY (game_id, player_id) REFERENCES gameplayers(game_id, player_id),
    ADD FOREIGN KEY (card_id) REFERENCES cards(card_id);

-- Match the expansion name used in the cards table.
UPDATE games SET expansion_set = 'Base 2E' WHERE expansion_set = 'Base';

COMMIT;
