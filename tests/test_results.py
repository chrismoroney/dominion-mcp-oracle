"""Ties, shared wins, final decks and clear_db safeguards (offline)."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
from test_recording_tools import oracle, call

spec = importlib.util.spec_from_file_location('clear_db', Path(__file__).parents[1] / 'clear_db.py')
clear_db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clear_db)


class FakeCursor:
    def __init__(self, turns=None, changes=()):
        self.turns, self.changes = turns or {}, changes
        self.players, self.game, self.decks, self.rows = {}, None, {}, []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=()):
        sql = ' '.join(sql.split())
        if 'FROM games WHERE' in sql:
            self.rows = [('G-1',)]
        elif 'seat_order FROM gameplayers' in sql:
            self.rows = [('Alice', 1), ('Bob', 2)]
        elif 'FROM gameplayers' in sql:
            self.rows = [('Alice',), ('Bob',)]
        elif 'UNION' in sql:
            self.rows = [(player, turn) for player, last in self.turns.items() for turn in range(1, last + 1)]
        elif sql.startswith('UPDATE gameplayers'):
            self.players[params[4]] = params[:3]
        elif sql.startswith('UPDATE games'):
            self.game = params[:2]
        elif sql.startswith('DELETE FROM finaldeck'):
            self.decks.pop(params[1], None)
        elif sql.startswith('INSERT INTO finaldeck'):
            self.decks.setdefault(params[1], {})[params[2]] = params[3]
        elif 'FROM finaldeck' in sql:
            self.rows = [(player, card, count) for player, deck in self.decks.items() for card, count in deck.items()]
        elif 'VP_TOKEN' in sql:
            self.rows = []
        elif "name IN ('Platinum', 'Colony')" in sql:
            self.rows = []
        elif 'FROM gameevents' in sql:
            assert "c.rules_text IS DISTINCT FROM 'Event'" in sql  # Events never enter a deck
            self.rows = list(self.changes)
        elif 'FROM cards' in sql:
            self.rows = [(name, name, name in ('Estate', 'Duchy', 'Province')) for name in params[0]]
        else:
            raise AssertionError(f'Unexpected SQL: {sql}')

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows


class FinishTests(unittest.TestCase):
    def finish(self, winner, scores, ranks, turns=None, changes=(), **kwargs):
        self.cur, self.conn = FakeCursor(turns, changes), MagicMock()
        self.conn.cursor.return_value = self.cur
        with patch.object(oracle, 'get_db_connection', return_value=self.conn), \
                patch.object(oracle, 'resolve_player_id', side_effect=lambda cur, name: name), \
                patch.object(oracle, 'resolve_card_id', side_effect=lambda cur, name: name):
            return call('finish_game', 'G-1', winner, dict(zip(('Alice', 'Bob'), scores)),
                        dict(zip(('Alice', 'Bob'), ranks)), **kwargs)

    def assert_rejected(self, result, text):
        self.assertIn('Failed', result)
        self.assertIn(text, result)
        self.conn.commit.assert_not_called()

    def test_fewer_turns_wins_a_tie(self):
        turns = {'Alice': 12, 'Bob': 11}
        self.assertIn('winner Bob', self.finish('Bob', (30, 30), (2, 1), turns))
        self.assert_rejected(self.finish('Alice', (30, 30), (1, 2), turns), 'so Bob places higher')
        self.assert_rejected(self.finish(None, (30, 30), (1, 1), turns), 'so Bob places higher')

    def test_equal_turns_share_the_win(self):
        turns = {'Alice': 12, 'Bob': 12}
        self.assertIn('shared win for Alice, Bob, 30 VP', self.finish(None, (30, 30), (1, 1), turns))
        self.assertEqual(self.cur.game, (None, 30))
        self.assert_rejected(self.finish('Alice', (30, 30), (1, 2), turns), 'share the same placement')

    def test_extra_turns_are_left_out_of_the_count(self):
        self.assertEqual(oracle.RECORDED_TURNS.count('extra_turn = 0'), 2)

    def test_turns_are_counted_around_the_table(self):
        seats = {'Alice': 1, 'Bob': 2, 'Cat': 3}
        for recorded, counts in (({'Alice': {1, 2, 3}, 'Bob': {1, 3}, 'Cat': {1, 2}}, (3, 3, 2)),
                                 ({'Alice': {1, 3}, 'Bob': {1}, 'Cat': {1, 2}}, (3, 2, 2)),
                                 ({'Alice': {1}, 'Cat': {1, 2}}, (2, None, 2)), ({}, (None, None, None))):
            with self.subTest(recorded=recorded):
                turns = oracle.count_turns(recorded, seats)
                self.assertEqual(tuple(turns.get(player) for player in seats), counts)
        self.assertEqual(oracle.count_turns({'Alice': {1, 3}}, {'Alice': None, 'Bob': 1}), {'Alice': 2})

    def test_reported_turns_override_the_log(self):
        self.assertIn('winner Alice', self.finish('Alice', (30, 30), (1, 2), {'Alice': 12, 'Bob': 12},
                                                  turns_taken={'Alice': 11, 'Bob': 12}))
        self.assertEqual(self.cur.players['Alice'], (30, 1, 11))

    def test_unknown_turn_counts_are_not_guessed(self):
        self.assertIn('winner Alice', self.finish('Alice', (30, 30), (1, 2)))

    def test_turns_do_not_matter_without_a_tie(self):
        self.assertIn('winner Alice', self.finish('Alice', (31, 30), (1, 2), {'Alice': 12, 'Bob': 11}))

    def test_invalid_shared_wins(self):
        self.assert_rejected(self.finish(None, (31, 30), (1, 1)), 'equal scores')
        self.assert_rejected(self.finish(None, (31, 30), (1, 2)), 'Name the winner')
        self.assert_rejected(self.finish('Alice', (30, 30), (1, 1)), 'winner_identifier to null')

    def test_partial_turn_counts_rejected(self):
        self.assert_rejected(self.finish('Alice', (31, 30), (1, 2), turns_taken={'Alice': 3}), 'exactly all')

    def test_reported_decks_saved_and_missing_ones_only_calculated(self):
        result = self.finish('Alice', (31, 30), (1, 2), changes=[('Bob', 'Silver', 2), ('Bob', 'Estate', -3)],
                             final_decks={'Alice': {'Copper': 7, 'Gold': 2}})
        self.assertEqual(self.cur.decks, {'Alice': {'Copper': 7, 'Gold': 2}})
        self.assertIn('not saved', result)
        self.assertIn('- Bob: 7 Copper, 2 Silver', result)
        self.assertNotIn('- Alice', result.split('No final deck is saved')[1])

    def test_bad_decks_rejected(self):
        self.assert_rejected(self.finish('Alice', (31, 30), (1, 2), final_decks={'Cat': {'Copper': 1}}), 'not a player')
        self.assert_rejected(self.finish('Alice', (31, 30), (1, 2), final_decks={'Bob': {'Copper': 0}}), 'at least 1')


class ScoreDeckTests(unittest.TestCase):
    def test_deck_points(self):
        for deck, points in (({'Copper': 7, 'Estate': 3}, 3), ({'Province': 4, 'Duchy': 2, 'Curse': 3}, 27),
                             ({'Colony': 2, 'Harem': 1, 'Nobles': 1, 'Island': 1, 'Mill': 1}, 27),
                             ({'Gardens': 3, 'Copper': 26}, 6), ({'Gardens': 3, 'Copper': 27}, 9),
                             ({'Duke': 2, 'Duchy': 3}, 15), ({'Duke': 2}, 0)):
            with self.subTest(deck=deck):
                self.assertEqual(oracle.score_deck(deck), points)


class ClearDbTests(unittest.TestCase):
    def clear(self, game_ids, answer):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [('G-1', None, 3, '')]
        with patch('builtins.print'):
            count = clear_db.clear_games(conn, game_ids, confirm=lambda prompt: answer)
        deletes = [c.args for c in cur.execute.call_args_list if c.args[0].startswith('DELETE')]
        return count, deletes, conn

    def test_only_confirmed_games_are_deleted(self):
        count, deletes, conn = self.clear(['G-1'], 'delete 1')
        self.assertEqual(count, 1)
        self.assertEqual([args[1] for args in deletes], [(['G-1'],)] * len(clear_db.TABLES))
        conn.commit.assert_called_once()

    def test_anything_else_deletes_nothing(self):
        for game_ids, answer in ((['G-1'], 'yes'), (['G-1'], ''), (['G-1', 'G-9'], 'delete 1')):
            count, deletes, conn = self.clear(game_ids, answer)
            self.assertEqual((count, deletes), (0, []))
            conn.commit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
