"""log_complete_turn must record reported Treasures and infer only as a fallback (offline)."""
import unittest
from unittest.mock import MagicMock, patch
from test_recording_tools import oracle, call

# id: (name, cost, plus_coin, is_treasure)
CARDS = {
    'B012': ('Market', 5, 1, False), 'B016': ('Moat', 2, 0, False),
    'B021': ('Smithy', 4, 0, False), 'B027': ('Copper', 0, 0, True),
    'B028': ('Silver', 3, 0, True), 'B029': ('Gold', 6, 0, True),
    'B030': ('Estate', 2, 0, False), 'P021': ('Platinum', 9, 0, True),
}
NAMES = {card_id: card[0] for card_id, card in CARDS.items()}


class FakeCursor:
    def __init__(self):
        self.events, self.hand, self.rows = [], {}, []

    def execute(self, sql, params=()):
        sql = ' '.join(sql.split())
        if sql.startswith('INSERT INTO gameevents'):
            self.events.append((params[3], NAMES[params[4]], params[5]))
        elif sql.startswith('INSERT INTO turnstartinghands'):
            self.hand[NAMES[params[3]]] = params[4]
        elif "name IN ('Platinum', 'Colony')" in sql or 'name = ANY(%s)' in sql:  # no Omens either
            self.rows = []
        elif 'plus_coin > 0' in sql:
            values = {'P021': 5, 'B029': 3, 'B028': 2, 'B027': 1}
            self.rows = [(c, value) for c, value in values.items() if c in params[0]]
        elif 'is_treasure' in sql:
            self.rows = [(c,) for c in params[0] if CARDS[c][3]]
        elif 'SELECT cost_coin' in sql:
            self.rows = [(CARDS[params[0]][1],)]
        elif 'SELECT plus_coin' in sql:
            self.rows = [(CARDS[params[0]][2],)]
        else:
            raise AssertionError(f'Unexpected SQL: {sql}')

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass


def resolve(cur, identifier):
    for card_id, name in NAMES.items():
        if identifier.lower() in (card_id.lower(), name.lower()):
            return card_id
    raise ValueError(f"Card '{identifier}' unknown")


class CompleteTurnTests(unittest.TestCase):
    def setUp(self):
        self.cur = FakeCursor()
        self.conn = MagicMock()
        self.conn.cursor.return_value = self.cur
        for target in (patch.object(oracle, 'get_db_connection', return_value=self.conn),
                       patch.object(oracle, 'resolve_player_id', side_effect=lambda cur, name: name),
                       patch.object(oracle, 'check_turn', side_effect=lambda cur, game, player, turn, correction: player),
                       patch.object(oracle, 'resolve_card_id', side_effect=resolve)):
            target.start()
            self.addCleanup(target.stop)

    def turn(self, hand, played, buys, draws=None, **kwargs):
        return call('log_complete_turn', 'G-test', 'Alice', 1, hand, played, buys, draws, **kwargs)

    def test_overpaying_records_every_reported_treasure(self):
        result = self.turn({'Copper': 3, 'Estate': 2}, {'Copper': 3}, {'Moat': 1})
        self.assertEqual(self.cur.events, [('PLAY', 'Copper', 3), ('BUY', 'Moat', 1), ('CLEANUP', 'Estate', 2)])
        self.assertNotIn('WARNING', result)

    def test_treasures_recorded_without_a_buy(self):
        self.turn({'Copper': 2, 'Estate': 3}, {'Copper': 2}, {})
        self.assertEqual(self.cur.events, [('PLAY', 'Copper', 2), ('CLEANUP', 'Estate', 3)])

    def test_unplayed_part_of_reported_treasure_is_cleaned_up(self):
        self.turn({'Copper': 5}, {'Copper': 3}, {'Silver': 1})
        self.assertEqual(self.cur.events, [('PLAY', 'Copper', 3), ('BUY', 'Silver', 1), ('CLEANUP', 'Copper', 2)])

    def test_actions_then_draws_then_treasures(self):
        self.turn({'Smithy': 1, 'Copper': 4}, {'Copper': 5, 'Smithy': 1, 'Silver': 1}, {'Gold': 1},
                  ['Copper', 'Silver', 'Estate'])
        self.assertEqual(self.cur.events, [
            ('PLAY', 'Smithy', 1), ('DRAW', 'Copper', 1), ('DRAW', 'Silver', 1), ('DRAW', 'Estate', 1),
            ('PLAY', 'Copper', 5), ('PLAY', 'Silver', 1), ('BUY', 'Gold', 1), ('CLEANUP', 'Estate', 1)])

    def test_zero_reports_no_treasure_played(self):
        result = self.turn({'Copper': 5}, {'Copper': 0}, {'Copper': 1})
        self.assertEqual(self.cur.events, [('BUY', 'Copper', 1), ('CLEANUP', 'Copper', 5)])
        self.assertNotIn('WARNING', result)

    def test_ids_and_casing_match_names(self):
        self.turn({'Copper': 4, 'estate': 1}, {'b027': 4}, {'B028': 1})
        self.assertEqual(self.cur.hand, {'Copper': 4, 'Estate': 1})
        self.assertEqual(self.cur.events, [('PLAY', 'Copper', 4), ('BUY', 'Silver', 1), ('CLEANUP', 'Estate', 1)])

    def test_other_treasures_count_as_reported(self):
        self.turn({'Platinum': 1, 'Copper': 4}, {'Platinum': 1}, {'Silver': 1})
        self.assertEqual(self.cur.events, [('PLAY', 'Platinum', 1), ('BUY', 'Silver', 1), ('CLEANUP', 'Copper', 4)])

    def test_unlisted_treasures_are_inferred_with_a_warning(self):
        result = self.turn({'Market': 1, 'Gold': 1, 'Copper': 3}, {'Market': 1}, {'Market': 1}, ['Estate'])
        self.assertIn('WARNING: no Treasures were listed', result)
        self.assertEqual(self.cur.events, [
            ('PLAY', 'Market', 1), ('DRAW', 'Estate', 1), ('PLAY', 'Gold', 1), ('PLAY', 'Copper', 1),
            ('BUY', 'Market', 1), ('CLEANUP', 'Copper', 2), ('CLEANUP', 'Estate', 1)])

    def test_platinum_is_inferred_first(self):
        result = self.turn({'Platinum': 1, 'Gold': 1, 'Copper': 3}, {}, {'Gold': 1})
        self.assertIn('WARNING', result)
        self.assertEqual(self.cur.events, [('PLAY', 'Platinum', 1), ('PLAY', 'Gold', 1), ('BUY', 'Gold', 1),
                                           ('CLEANUP', 'Copper', 3)])

    def test_unlisted_treasures_without_a_buy_also_warn(self):
        result = self.turn({'Copper': 2, 'Estate': 3}, {}, {})
        self.assertIn('WARNING: no Treasures were listed', result)
        self.assertEqual(self.cur.events, [('CLEANUP', 'Copper', 2), ('CLEANUP', 'Estate', 3)])

    def test_no_warning_when_no_treasure_was_available(self):
        self.assertNotIn('WARNING', self.turn({'Estate': 3}, {}, {}))

    def test_unknown_card_rolls_back(self):
        self.assertIn('Failed', self.turn({'Coper': 5}, {}, {}))
        self.conn.rollback.assert_called_once()
        self.conn.commit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
