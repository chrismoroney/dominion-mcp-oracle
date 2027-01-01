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
            patch.object(oracle, 'check_turn', side_effect=lambda cur, game, player, turn, correction: player),
            patch.object(oracle, 'resolve_card_id', side_effect=lambda cur, name: name),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_remove_one_exact_event(self):
        self.cur.fetchall.return_value = [(12,)]
        result = call('remove_game_event', 'G-520', 'Dad', 3, 'cleanup', 'Estate', 1)
        self.assertIn('Removed one CLEANUP', result)
        self.assertEqual(self.cur.execute.call_args.args[1], (12,))
        self.conn.commit.assert_called_once()

    def test_remove_missing_or_ambiguous_does_not_delete(self):
        for rows in ([], [(12,), (13,)]):
            with self.subTest(rows=rows):
                self.cur.reset_mock()
                self.cur.fetchall.return_value = rows
                self.assertIn('No changes made', call('remove_game_event', 'G-520', 'Dad', 3, 'CLEANUP', 'Estate', 1))
                self.assertFalse(any('DELETE' in c.args[0] for c in self.cur.execute.call_args_list))

    def test_identical_events_are_listed_and_one_can_be_picked(self):
        args = ('remove_game_event', 'G-520', 'Dad', 3, 'PLAY', 'Smithy', 1)
        self.cur.fetchall.return_value = [(12,), (13,), (14,)]
        self.assertIn('found 3 (12, 13, 14). Call again with the event_id', call(*args))
        self.cur.fetchall.return_value = [(13,)]
        self.assertIn('Removed one PLAY', call(*args, event_id=13))
        self.assertEqual(self.cur.execute.call_args_list[-2].args[1][-1], 13)
        self.assertEqual(self.cur.execute.call_args.args[1], (13,))

    def test_card_set_aside_by_blockade_must_be_a_gain(self):
        """Blockade gains the card, so recording only SET_ASIDE would leave it out of calculated decks."""
        self.cur.fetchall.return_value = [('Blockade', 'Blockade'), ('Haven', 'Haven'), ('Island', 'Island')]
        batch = [oracle.RecordedEvent(action_type=action, card_identifier=card, quantity=1, cause=cause)
                 for action, card, cause in (('PLAY', 'Blockade', None), ('SET_ASIDE', 'Island', 'Blockade'))]
        for result in (call('log_game_event', 'G-520', 'Dad', 3, 'SET_ASIDE', 'Island', 1, from_zone='SUPPLY', cause='Blockade'),
                       call('log_ordered_events', 'G-520', 'Dad', 3, batch)):
            self.assertIn('GAIN with to_zone SET_ASIDE', result)
        self.conn.commit.assert_not_called()
        for action, cause, to_zone in (('GAIN', 'Blockade', 'SET_ASIDE'), ('SET_ASIDE', 'Haven', None)):
            self.assertIn('Successfully', call('log_game_event', 'G-520', 'Dad', 3, action, 'Island', 1, cause=cause, to_zone=to_zone))

    def finish(self, scores=None, ranks=None):
        self.cur.fetchone.return_value = ('G-520',)
        self.cur.fetchall.side_effect = lambda: ([('Dad',), ('Chris',)]
                                                 if 'FROM gameplayers' in self.cur.execute.call_args.args[0] else [])
        with patch.object(oracle, 'check_scores', return_value=''):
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
        for uses, text in ((True, 'in use'), (False, 'not in use'), (None, 'not recorded')):
            self.cur.fetchone.return_value = ('Turns 3-10 simulated', uses, False)
            self.assertEqual(call('get_game_notes', 'G-520'), f'Platinum and Colony: {text}.\nTurns 3-10 simulated')

    def test_notes_show_a_test_game(self):
        self.cur.fetchone.return_value = (None, False, True)
        self.assertEqual(call('get_game_notes', 'G-520'), 'This is a test game, so statistics leave it out.\n'
                         'Platinum and Colony: not in use.\nNo notes recorded.')

    def updates(self):
        return [c.args[1] for c in self.cur.execute.call_args_list if c.args[0].startswith('UPDATE')]

    def test_set_test_game_changes_only_games_that_differ(self):
        self.cur.fetchall.return_value = [('G-1', False), ('G-2', True), ('G-3', False)]
        result = call('set_test_game', ['G-1', ' G-2 ', 'G-3', 'G-1'], True)
        self.assertEqual(result, 'Marked 2 game(s) as test games: G-1, G-3.\nAlready test games: G-2.')
        self.assertEqual(self.updates(), [(True, ['G-1', 'G-3'])])
        self.conn.commit.assert_called_once()

    def test_set_test_game_can_unmark(self):
        self.cur.fetchall.return_value = [('G-1', True)]
        self.assertEqual(call('set_test_game', ['G-1'], False), 'Marked 1 game(s) as normal games: G-1.')
        self.assertEqual(self.updates(), [(False, ['G-1'])])

    def test_set_test_game_changes_nothing_if_any_id_is_wrong(self):
        self.cur.fetchall.return_value = [('G-1', False)]
        self.assertEqual(call('set_test_game', ['G-1', 'G-99', 'G-98'], True), 'No changes made: Not found: G-99, G-98.')
        for ids in ([], ['G-1', ' ']):
            self.assertIn('No changes made', call('set_test_game', ids, True))
        self.assertEqual(self.updates(), [])
        self.conn.commit.assert_not_called()

    def test_ordered_events_preserve_input_sequence(self):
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

    def test_turn_log_orders_by_sequence(self):
        self.cur.fetchall.side_effect = [
            [dict(event_id=event_id, player_id='P001', active_player_id=active, extra_turn=0, action_type='PLAY',
                  card_name=card, quantity=1, from_zone=None, to_zone=None, cause_name=None,
                  owner_name=None, token=None) for event_id, active, card in ((7, None, 'Smithy'), (8, 'P002', None))],
            [], [],  # no normal or extra turns without a record
            [('P001', 'Chris'), ('P002', 'Dad')], []]
        result = call('get_turn_log', 'G-test', 3)
        self.assertIn('ORDER BY e.event_id', self.cur.execute.call_args_list[0].args[0])
        self.assertIn('PLAY: 1x Smithy [7]', result)
        self.assertIn('PLAY: 1x Nothing [8]', result)
        self.assertIn('Player Chris (P001), Turn 3:', result)
        self.assertIn("Player Chris (P001), Turn 3 (Dad (P002)'s turn):", result)

    def logged_actions(self):
        return [c.args[1][3] for c in self.cur.execute.call_args_list
                if 'INSERT INTO gameevents' in c.args[0]]

    def test_cleanup_can_be_disabled(self):
        self.cur.fetchone.return_value = None
        call('log_complete_turn', 'G-520', 'Dad', 3,
             {'Estate': 1}, {}, {}, auto_cleanup=False)
        self.assertNotIn('CLEANUP', self.logged_actions())
        self.conn.commit.assert_called_once()

    def test_cleanup_default_is_compatible(self):
        self.cur.fetchone.return_value = None
        call('log_complete_turn', 'G-520', 'Dad', 3, {'Estate': 1}, {}, {})
        self.assertIn('CLEANUP', self.logged_actions())


if __name__ == '__main__':
    unittest.main()
