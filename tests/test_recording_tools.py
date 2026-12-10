"""Offline regression tests: no database credentials or live mutations."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location('oracle', Path(__file__).parents[1] / 'mcp/mcp_oracle.py')
oracle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oracle)


def call(name, *args, **kwargs):
    tool = getattr(oracle, name)
    return getattr(tool, 'fn', tool)(*args, **kwargs)


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.cur = self.conn.cursor.return_value
        self.cur.__enter__.return_value = self.cur
        self.cur.rowcount = 1
        self.patches = [
            patch.object(oracle, 'get_db_connection', return_value=self.conn),
            patch.object(oracle, 'resolve_player_id', side_effect=lambda cur, name: name),
            patch.object(oracle, 'resolve_card_id', side_effect=lambda cur, name: name),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_remove_one_exact_event(self):
        self.cur.fetchall.return_value = [('(1,2)',)]
        result = call('remove_game_event', 'G-520', 'Dad', 3, 'cleanup', 'Estate', 1)
        self.assertIn('Removed one CLEANUP', result)
        self.assertEqual(self.cur.execute.call_args.args[1], ('(1,2)',))
        self.conn.commit.assert_called_once()

    def test_remove_missing_or_ambiguous_does_not_delete(self):
        for rows in ([], [('(1,2)',), ('(1,3)',)]):
            with self.subTest(rows=rows):
                self.cur.reset_mock()
                self.cur.fetchall.return_value = rows
                self.assertIn('No changes made', call('remove_game_event', 'G-520', 'Dad', 3, 'CLEANUP', 'Estate', 1))
                self.assertFalse(any('DELETE' in c.args[0] for c in self.cur.execute.call_args_list))

    def finish(self, scores=None, ranks=None):
        self.cur.fetchone.return_value = ('G-520',)
        self.cur.fetchall.return_value = [('Dad',), ('Chris',)]
        return call('finish_game', 'G-520', 'Dad',
                    scores if scores is not None else {'Dad': 20, 'Chris': 15},
                    ranks if ranks is not None else {'Dad': 1, 'Chris': 2})

    def test_finish_updates_all_players_and_game(self):
        self.assertIn('winner Dad, 20 VP', self.finish())
        updates = [c for c in self.cur.execute.call_args_list if c.args[0].strip().startswith('UPDATE')]
        self.assertEqual(len(updates), 3)
        self.conn.commit.assert_called_once()

    def test_incomplete_results_rejected_before_updates(self):
        self.assertIn('exactly all players', self.finish(scores={'Dad': 20}))
        self.assertFalse(any(c.args[0].strip().startswith('UPDATE') for c in self.cur.execute.call_args_list))
        self.conn.rollback.assert_called_once()

    def test_winner_must_match_reported_placement(self):
        self.assertIn('Reported winner', self.finish(ranks={'Dad': 2, 'Chris': 1}))
        self.conn.commit.assert_not_called()

    def test_database_error_rolls_back_results(self):
        def execute(sql, params):
            if 'UPDATE games SET' in sql:
                raise RuntimeError('write failed')
        self.cur.execute.side_effect = execute
        self.assertIn('Failed to finish', self.finish())
        self.conn.rollback.assert_called_once()
        self.conn.commit.assert_not_called()

    def test_note_missing_game_rolls_back(self):
        self.cur.rowcount = 0
        self.assertIn('not found', call('add_game_note', 'missing', 'Simulated'))
        self.conn.rollback.assert_called_once()

    def test_note_append_and_read(self):
        self.assertIn('Added note', call('add_game_note', 'G-520', 'Turns 3-10 simulated'))
        self.assertEqual(self.cur.execute.call_args.args[1], ('Turns 3-10 simulated', 'G-520'))
        self.cur.fetchone.return_value = ('Turns 3-10 simulated',)
        self.assertEqual(call('get_game_notes', 'G-520'), 'Turns 3-10 simulated')

    def test_ordered_events_preserve_input_sequence(self):
        self.cur.fetchone.return_value = (True,)
        events = [oracle.RecordedEvent(action_type=action, card_identifier=card, quantity=qty)
                  for action, card, qty in [('PLAY', 'Smithy', 1), ('DRAW', 'Copper', 3),
                                           ('PLAY', 'Copper', 3), ('BUY', 'Silver', 1),
                                           ('CLEANUP', 'Estate', 1)]]
        self.assertIn('Recorded 5 ordered events', call('log_ordered_events', 'G-test', 'Chris', 3, events))
        inserts = [c.args[1] for c in self.cur.execute.call_args_list
                   if 'INSERT INTO gameevents' in c.args[0]]
        self.assertEqual([(row[3], row[4], row[5]) for row in inserts],
                         [(e.action_type, e.card_identifier, e.quantity) for e in events])
        self.conn.commit.assert_called_once()

    def test_ordered_events_require_migration(self):
        self.cur.fetchone.return_value = (False,)
        event = oracle.RecordedEvent(action_type='PLAY', card_identifier='Smithy', quantity=1)
        self.assertIn('Apply migrations/', call('log_ordered_events', 'G-test', 'Chris', 3, [event]))
        self.conn.commit.assert_not_called()
        self.conn.rollback.assert_called_once()

    def test_turn_log_orders_by_sequence(self):
        self.cur.fetchone.return_value = (True,)
        self.cur.fetchall.return_value = [dict(player_id='Chris', action_type='PLAY', card_id='Smithy', quantity=1)]
        result = call('get_turn_log', 'G-test', 3)
        self.assertIn('ORDER BY recorded_order', self.cur.execute.call_args.args[0])
        self.assertIn('PLAY: 1x Smithy', result)

    def test_unmigrated_log_warns_instead_of_claiming_order(self):
        self.cur.fetchone.return_value = (False,)
        self.cur.fetchall.return_value = [dict(player_id='Chris', action_type='BUY', card_id='Silver', quantity=1)]
        self.assertIn('WARNING: order is unspecified', call('get_turn_log', 'G-test', 3))

    def test_cleanup_can_be_disabled(self):
        self.cur.fetchone.return_value = None
        call('log_complete_turn', 'G-520', 'Dad', 3,
             {'Estate': 1}, {}, {}, auto_cleanup=False)
        self.assertFalse(any("'CLEANUP'" in c.args[0] for c in self.cur.execute.call_args_list))
        self.conn.commit.assert_called_once()

    def test_cleanup_default_is_compatible(self):
        self.cur.fetchone.return_value = None
        call('log_complete_turn', 'G-520', 'Dad', 3, {'Estate': 1}, {}, {})
        self.assertTrue(any("'CLEANUP'" in c.args[0] for c in self.cur.execute.call_args_list))


if __name__ == '__main__':
    unittest.main()
