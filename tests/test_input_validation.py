"""Bad input must be rejected without writing anything (offline)."""
import unittest
from unittest.mock import MagicMock, patch
from test_recording_tools import oracle, call


class FakeCursor:
    def __init__(self):
        self.winning_score, self.roster, self.events, self.hands, self.rows = None, ['Alice', 'Bob'], [], [], []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def close(self):
        pass

    def execute(self, sql, params=()):
        sql = ' '.join(sql.split())
        if sql.startswith('INSERT INTO gameevents'):
            self.events.append(tuple(params))
        elif sql.startswith('INSERT INTO turnstartinghands'):
            self.hands.append(tuple(params))
        elif 'FROM games g' in sql:
            self.rows = [(self.winning_score, p) for p in self.roster] if params[0] == 'G-1' else []
        elif "name IN ('Platinum', 'Colony')" in sql or 'name = ANY(%s)' in sql:  # no Omens either
            self.rows = []
        elif 'ORDER BY event_id DESC' in sql:
            turn = [(p, a, c, q, zone, cause, to, owner, token, active, extra)
                    for g, p, t, a, c, q, active, extra, zone, cause, to, owner, token in self.events if (g, t) == params[:2]]
            self.rows = turn[::-1][:params[2]]
        elif 'pg_advisory_xact_lock' in sql or 'is_treasure' in sql:
            self.rows = []
        else:
            raise AssertionError(f'Unexpected SQL: {sql}')

    def fetchall(self):
        return self.rows


def event(action='PLAY', card='Smithy', quantity=1):
    return oracle.RecordedEvent(action_type=action, card_identifier=card, quantity=quantity)


class InputValidationTests(unittest.TestCase):
    def setUp(self):
        self.cur = FakeCursor()
        self.conn = MagicMock()
        self.conn.cursor.return_value = self.cur
        for target in (patch.object(oracle, 'get_db_connection', return_value=self.conn),
                       patch.object(oracle, 'resolve_player_id', side_effect=lambda cur, name: name),
                       patch.object(oracle, 'resolve_card_id', side_effect=lambda cur, name: name)):
            target.start()
            self.addCleanup(target.stop)

    def log(self, game='G-1', player='Alice', turn=1, action='BUY', card='Silver', quantity=1, **kwargs):
        return call('log_game_event', game, player, turn, action, card, quantity, **kwargs)

    def assert_rejected(self, result, text):
        self.assertIn('Failed', result)
        self.assertIn(text, result)
        self.conn.commit.assert_not_called()
        self.assertEqual((self.cur.events, self.cur.hands), ([], []))

    def test_misspelled_action_is_rejected_with_a_suggestion(self):
        self.assert_rejected(self.log(action='BYU'), 'Did you mean BUY?')

    def test_misspelling_rejects_the_whole_ordered_batch(self):
        self.assert_rejected(call('log_ordered_events', 'G-1', 'Alice', 1, [event(), event('DRWA')]),
                             'Did you mean DRAW?')

    def test_action_spelling_variants_are_normalized(self):
        for given, stored in ((' buy ', 'BUY'), ('vp token', 'VP_TOKEN'), ('Set-Aside', 'SET_ASIDE')):
            self.assertIn('Successfully', self.log(action=given))
            self.assertEqual(self.cur.events[-1][3], stored)

    def test_bad_quantities_turns_players_and_games(self):
        for kwargs, text in (({'quantity': 0}, 'at least 1'), ({'quantity': -3}, 'at least 1'),
                             ({'turn': 0}, '1 or higher'), ({'turn': -1}, '1 or higher'),
                             ({'player': 'Chris'}, 'Players: Alice, Bob'), ({'game': 'G-9'}, 'not found')):
            with self.subTest(kwargs=kwargs):
                self.assert_rejected(self.log(**kwargs), text)

    def test_complete_turn_and_hand_reject_negative_quantities(self):
        for hand, played, buys in (({'Copper': -1}, {}, {}), ({}, {'Copper': -1}, {}), ({}, {}, {'Copper': -1})):
            self.assert_rejected(call('log_complete_turn', 'G-1', 'Alice', 1, hand, played, buys), 'at least 0')
        self.assert_rejected(call('log_starting_hand', 'G-1', 'Alice', 1, {'Copper': -1}), 'at least 0')

    def test_complete_turn_and_hand_check_the_roster(self):
        self.assert_rejected(call('log_complete_turn', 'G-1', 'Chris', 1, {'Copper': 5}, {}, {}), 'not a player')
        self.assert_rejected(call('log_starting_hand', 'G-1', 'Chris', 1, {'Copper': 5}), 'not a player')

    def test_zero_in_hand_is_not_stored(self):
        self.assertIn('Successfully', call('log_starting_hand', 'G-1', 'Alice', 1, {'Copper': 5, 'Estate': 0}))
        self.assertEqual([row[3] for row in self.cur.hands], ['Copper'])

    def test_resent_batch_is_refused_unless_repeated(self):
        batch = [event('PLAY'), event('DRAW', 'Copper', 3)]
        args = ('log_ordered_events', 'G-1', 'Alice', 1, batch)
        self.assertIn('Recorded 2', call(*args))
        self.assertIn('repeat=True', call(*args))
        self.assertEqual(len(self.cur.events), 2)
        self.assertIn('Recorded 2', call(*args, repeat=True))
        self.assertEqual(len(self.cur.events), 4)

    def test_resent_single_event_is_refused_but_similar_ones_are_not(self):
        self.log()
        self.assertIn('repeat=True', self.log())
        for kwargs in ({'player': 'Bob'}, {'turn': 2}, {'card': 'Gold'}, {'quantity': 2},
                       {'extra_turn': 1}, {'active_player': 'Bob'}, {}):
            self.assertIn('Successfully', self.log(**kwargs))

    def test_identical_events_within_one_batch_are_allowed(self):
        self.assertIn('Recorded 3', call('log_ordered_events', 'G-1', 'Alice', 1, [event()] * 3))

    def test_event_on_another_players_turn(self):
        self.assertIn("Turn 1 (extra turn 1, Bob's turn)",
                      self.log(action='GAIN', card='Curse', active_player='Bob', extra_turn=1))
        self.assertEqual(self.cur.events, [('G-1', 'Alice', 1, 'GAIN', 'Curse', 1, 'Bob', 1, None, None, None, None, None)])
        self.assertIn("Bob's turn", call('log_ordered_events', 'G-1', 'Alice', 1, [event('DISCARD')],
                                         active_player='Bob'))
        self.assertEqual(self.cur.events[-1][6:8], ('Bob', 0))

    def test_active_player_defaults_to_the_player(self):
        self.log()
        self.assertEqual(self.cur.events[0][6:8], ('Alice', 0))

    def test_bad_active_player_or_extra_turn_is_rejected(self):
        self.assert_rejected(self.log(active_player='Chris'), 'not a player')
        self.assert_rejected(self.log(extra_turn=-1), 'extra_turn must be')
        self.assert_rejected(call('log_starting_hand', 'G-1', 'Alice', 1, {'Copper': 5}, extra_turn=-1),
                             'extra_turn must be')

    def test_finished_game_needs_correction(self):
        self.cur.winning_score = 0
        self.assert_rejected(self.log(), 'already finished')
        self.assert_rejected(call('log_starting_hand', 'G-1', 'Alice', 1, {'Copper': 5}), 'already finished')
        self.assertIn('Successfully', self.log(correction=True))


class FinishConsistencyTests(unittest.TestCase):
    def finish(self, scores, ranks, winner='Alice'):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        # Every player already has a saved deck, so none are calculated here.
        cur.fetchall.side_effect = lambda: [(name, 'Copper', 7) if 'FROM finaldeck' in cur.execute.call_args.args[0]
                                            else (name,) for name in scores]
        with patch.object(oracle, 'get_db_connection', return_value=conn), \
                patch.object(oracle, 'count_recorded_turns', return_value={}), \
                patch.object(oracle, 'check_scores', return_value=''), \
                patch.object(oracle, 'resolve_player_id', side_effect=lambda cur, name: name):
            return call('finish_game', 'G-1', winner, scores, ranks), conn

    def test_contradictory_results_are_rejected(self):
        for scores, ranks in (({'Alice': 10, 'Bob': 50}, {'Alice': 1, 'Bob': 2}),
                              ({'Alice': 50, 'Bob': 10, 'Cat': 20}, {'Alice': 1, 'Bob': 2, 'Cat': 3})):
            result, conn = self.finish(scores, ranks)
            self.assertIn('despite scoring more', result)
            conn.commit.assert_not_called()

    def test_tiebreaks_and_shared_lower_places_are_allowed(self):
        for ranks in ({'Alice': 1, 'Bob': 2, 'Cat': 3}, {'Alice': 1, 'Bob': 3, 'Cat': 2},
                      {'Alice': 1, 'Bob': 2, 'Cat': 2}):
            self.assertIn('winner Alice', self.finish({'Alice': 30, 'Bob': 30, 'Cat': 20 if ranks['Cat'] >= ranks['Bob'] else 30}, ranks)[0])


if __name__ == '__main__':
    unittest.main()
