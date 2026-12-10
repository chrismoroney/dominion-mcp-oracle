-- Run once in Neon SQL Editor before relying on ordered event logs.
-- Existing rows receive numbers in database scan order, NOT reconstructed gameplay
-- order. This reliably records insertion order only for subsequent events.
BEGIN;
ALTER TABLE gameevents
    ADD COLUMN IF NOT EXISTS recorded_order bigint GENERATED ALWAYS AS IDENTITY;
CREATE INDEX IF NOT EXISTS gameevents_turn_recorded_order_idx
    ON gameevents (game_id, turn_number, recorded_order);
COMMIT;
