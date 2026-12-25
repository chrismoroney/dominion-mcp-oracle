"""Platinum and Colony are refused in games set up without them (offline)."""
import unittest
from unittest.mock import MagicMock, patch
from test_recording_tools import oracle, call


class FakeCursor:
    """Card IDs are card names here. Raises on writes unless the test expects them."""

    def __init__(self, uses, recorded=()):
        self.uses, self.recorded, self.writes, self.rows, self.rowcount = uses, recorded, [], [], 1

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def close(self):
        pass

    def execute(self, sql, params=()):
        sql = ' '.join(sql.split())
        if sql.startswith(('INSERT', 'UPDATE')):
            self.writes.append((sql, params))
        elif "name IN ('Platinum', 'Colony')" in sql:
            self.rows = [(name,) for name in ('Colony', 'Platinum') if name in params[0]]
        elif 'SELECT uses_platinum_colony' in sql:
            self.rows = [(self.uses,)]
        elif 'UNION SELECT card_id' in sql:
            self.rows = [(card,) for card in self.recorded]
        else:
            self.rows = []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class PlatinumColonyTests(unittest.TestCase):
    def run_tool(self, uses, name, *args, recorded=(), rowcount=1, **kwargs):
        self.cur, self.conn = FakeCursor(uses, recorded), MagicMock()
        self.cur.rowcount = rowcount
        self.conn.cursor.return_value = self.cur
        with patch.object(oracle, 'get_db_connection', return_value=self.conn), \
                patch.object(oracle, 'check_turn', side_effect=lambda cur, game, player, *rest: player), \
                patch.object(oracle, 'resolve_card_id', side_effect=lambda cur, name: name):
            return call(name, *args, **kwargs)

    def recording_calls(self, card):
        event = oracle.RecordedEvent(action_type='GAIN', card_identifier=card, quantity=1)
        silver = oracle.RecordedEvent(action_type='PLAY', card_identifier='Silver', quantity=1)
        return [('log_game_event', 'G-1', 'Alice', 1, 'BUY', card, 1),
                ('log_ordered_events', 'G-1', 'Alice', 1, [silver, event]),
                ('log_starting_hand', 'G-1', 'Alice', 1, {'Copper': 4, card: 1}),
                ('log_complete_turn', 'G-1', 'Alice', 1, {'Copper': 4, card: 1}, {'Copper': 4}, {}),
                ('log_complete_turn', 'G-1', 'Alice', 1, {'Copper': 5}, {'Copper': 5}, {card: 1}),
                ('log_complete_turn', 'G-1', 'Alice', 1, {'Copper': 5}, {'Copper': 5}, {}, [card])]

    def test_every_recording_tool_refuses_them_when_not_in_use(self):
        for card in ('Platinum', 'Colony'):
            for args in self.recording_calls(card):
                with self.subTest(card=card, args=args):
                    result = self.run_tool(False, *args)
                    self.assertIn(f'without Platinum and Colony, but this includes {card}', result)
                    self.conn.commit.assert_not_called()
                    self.conn.rollback.assert_called_once()

    def test_allowed_when_in_use_or_not_recorded(self):
        for uses in (True, None):
            for args in self.recording_calls('Colony'):
                with self.subTest(uses=uses, args=args):
                    self.assertNotIn('Failed', self.run_tool(uses, *args))
                    self.conn.commit.assert_called_once()

    def test_other_cards_and_zero_quantities_are_unaffected(self):
        for args in self.recording_calls('Gold'):
            self.assertNotIn('Failed', self.run_tool(False, *args))
        self.assertNotIn('Failed', self.run_tool(False, 'log_complete_turn', 'G-1', 'Alice', 1,
                                                 {'Copper': 5, 'Platinum': 0}, {'Copper': 5, 'Platinum': 0}, {'Colony': 0}))
        self.assertNotIn('Failed', self.run_tool(False, 'log_starting_hand', 'G-1', 'Alice', 1, {'Copper': 5, 'Platinum': 0}))

    def test_not_kingdom_cards(self):
        self.assertIn('not Kingdom cards', self.run_tool(True, 'set_kingdom_cards', 'G-1', ['Smithy', 'Colony']))
        self.assertEqual(self.cur.writes, [])

    def test_setting_can_be_corrected(self):
        self.assertIn('Platinum and Colony: in use.', self.run_tool(None, 'set_platinum_colony', 'G-1', True))
        self.assertEqual(self.cur.writes[0][1], (True, 'G-1'))
        self.assertIn('not in use', self.run_tool(None, 'set_platinum_colony', 'G-1', False, recorded=['Gold']))
        self.conn.commit.assert_called_once()

    def test_setting_cannot_contradict_the_records(self):
        result = self.run_tool(True, 'set_platinum_colony', 'G-1', False, recorded=['Gold', 'Platinum'])
        self.assertIn('Platinum already recorded', result)
        self.conn.commit.assert_not_called()

    def test_unknown_game(self):
        self.assertIn('not found', self.run_tool(None, 'set_platinum_colony', 'G-9', True, rowcount=0))
        self.conn.commit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
