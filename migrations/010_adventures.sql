-- Adds the Adventures cards, and which token a recorded TOKEN event is about.
-- Run once, after 009, from the project root, before restarting the updated MCP server. This
-- uses the database in .env and ignores any DATABASE_URL set in your shell:
--   DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/010_adventures.sql
-- Everything runs in one transaction: if any step fails, nothing changes.
BEGIN;

-- Set on TOKEN events only, and NULL for every other event.
ALTER TABLE gameevents ADD COLUMN token VARCHAR(20)
    CHECK (token IN ('PLUS_CARD', 'PLUS_ACTION', 'PLUS_BUY', 'PLUS_COIN', 'CHEAPER', 'TRASHING', 'ESTATE',
                     'MINUS_CARD', 'MINUS_COIN')),
    ADD CONSTRAINT gameevents_token_action_check CHECK ((token IS NOT NULL) = (action_type = 'TOKEN'));

-- rules_text is 'Traveller' for the upgrades of Page and Peasant, which are not in the Supply.
INSERT INTO cards (card_id, name, expansion, cost_coin, plus_coin, is_action, is_treasure, is_victory, is_attack,
                   is_reaction, rules_text) VALUES
    ('AD101', 'Treasure Hunter', 'Adventures', 3, 1, TRUE, FALSE, FALSE, FALSE, FALSE, 'Traveller'),
    ('AD102', 'Warrior', 'Adventures', 4, 0, TRUE, FALSE, FALSE, TRUE, FALSE, 'Traveller'),
    ('AD103', 'Hero', 'Adventures', 5, 2, TRUE, FALSE, FALSE, FALSE, FALSE, 'Traveller'),
    ('AD104', 'Champion', 'Adventures', 6, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Traveller'),
    ('AD105', 'Soldier', 'Adventures', 3, 2, TRUE, FALSE, FALSE, TRUE, FALSE, 'Traveller'),
    ('AD106', 'Fugitive', 'Adventures', 4, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Traveller'),
    ('AD107', 'Disciple', 'Adventures', 5, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Traveller'),
    ('AD108', 'Teacher', 'Adventures', 6, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Traveller'),
    ('AD201', 'Alms', 'Adventures', 0, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD202', 'Borrow', 'Adventures', 0, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD203', 'Quest', 'Adventures', 0, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD204', 'Save', 'Adventures', 1, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD205', 'Scouting Party', 'Adventures', 2, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD206', 'Travelling Fair', 'Adventures', 2, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD207', 'Bonfire', 'Adventures', 3, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD208', 'Expedition', 'Adventures', 3, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD209', 'Ferry', 'Adventures', 3, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD210', 'Plan', 'Adventures', 3, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD211', 'Mission', 'Adventures', 4, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD212', 'Pilgrimage', 'Adventures', 4, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD213', 'Ball', 'Adventures', 5, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD214', 'Raid', 'Adventures', 5, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD215', 'Seaway', 'Adventures', 5, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD216', 'Trade', 'Adventures', 5, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD217', 'Lost Arts', 'Adventures', 6, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD218', 'Training', 'Adventures', 6, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD219', 'Inheritance', 'Adventures', 7, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD220', 'Pathfinding', 'Adventures', 8, 0, FALSE, FALSE, FALSE, FALSE, FALSE, 'Event'),
    ('AD301', 'Amulet', 'Adventures', 3, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD302', 'Artificer', 'Adventures', 5, 1, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD303', 'Bridge Troll', 'Adventures', 5, 0, TRUE, FALSE, FALSE, TRUE, FALSE, 'Kingdom Card'),
    ('AD304', 'Caravan Guard', 'Adventures', 3, 0, TRUE, FALSE, FALSE, FALSE, TRUE, 'Kingdom Card'),
    ('AD305', 'Coin of the Realm', 'Adventures', 2, 1, FALSE, TRUE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD306', 'Distant Lands', 'Adventures', 5, 0, TRUE, FALSE, TRUE, FALSE, FALSE, 'Kingdom Card'),
    ('AD307', 'Dungeon', 'Adventures', 3, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD308', 'Duplicate', 'Adventures', 4, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD309', 'Gear', 'Adventures', 3, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD310', 'Giant', 'Adventures', 5, 1, TRUE, FALSE, FALSE, TRUE, FALSE, 'Kingdom Card'),
    ('AD311', 'Guide', 'Adventures', 3, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD312', 'Haunted Woods', 'Adventures', 5, 0, TRUE, FALSE, FALSE, TRUE, FALSE, 'Kingdom Card'),
    ('AD313', 'Hireling', 'Adventures', 6, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD314', 'Lost City', 'Adventures', 5, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD315', 'Magpie', 'Adventures', 4, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD316', 'Messenger', 'Adventures', 4, 2, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD317', 'Miser', 'Adventures', 4, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD318', 'Page', 'Adventures', 2, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD319', 'Peasant', 'Adventures', 2, 1, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD320', 'Port', 'Adventures', 4, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD321', 'Ranger', 'Adventures', 4, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD322', 'Ratcatcher', 'Adventures', 2, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD323', 'Raze', 'Adventures', 2, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD324', 'Relic', 'Adventures', 5, 2, FALSE, TRUE, FALSE, TRUE, FALSE, 'Kingdom Card'),
    ('AD325', 'Royal Carriage', 'Adventures', 5, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD326', 'Storyteller', 'Adventures', 5, 1, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD327', 'Swamp Hag', 'Adventures', 5, 0, TRUE, FALSE, FALSE, TRUE, FALSE, 'Kingdom Card'),
    ('AD328', 'Transmogrify', 'Adventures', 4, 0, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD329', 'Treasure Trove', 'Adventures', 5, 2, FALSE, TRUE, FALSE, FALSE, FALSE, 'Kingdom Card'),
    ('AD330', 'Wine Merchant', 'Adventures', 5, 4, TRUE, FALSE, FALSE, FALSE, FALSE, 'Kingdom Card');

COMMIT;
