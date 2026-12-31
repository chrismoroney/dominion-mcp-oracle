"""Favorite cards, win rates and strategy labels (offline; the SQL itself is not run)."""
import inspect
import unittest
from unittest.mock import MagicMock, patch
from test_recording_tools import oracle, call


def history(name, available, bought_in, copies=None, wins_with=0, wins_without=0):
    return dict(name=name, available=available, bought_in=bought_in, wins_with=wins_with,
                copies=bought_in if copies is None else copies, wins_without=wins_without)


def card(game, name, added=0, kind='is_action', trashed=0, won=False, attack=False, test=False):
    return dict(game_id=game, is_test=test, won=won, name=name, added=added, trashed=trashed, is_attack=attack,
                **{column: column == kind for column in ('is_action', 'is_treasure')})


def shared(placement_a, placement_b, score_a=None, score_b=None, test=False):
    return dict(is_test=test, placement_a=placement_a, placement_b=placement_b, score_a=score_a, score_b=score_b)


class AnalyticsTests(unittest.TestCase):
    def run_tool(self, name, rows, *args, player='P001', find=None, test_games=0, **kwargs):
        self.conn = MagicMock()
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.cur.fetchall.return_value = rows
        self.cur.fetchone.return_value = (test_games,)
        with patch.object(oracle, 'get_db_connection', return_value=self.conn), \
                patch.object(oracle, 'find_registered_player', return_value=player, side_effect=find):
            result = call(name, *args, **kwargs)
        self.conn.set_session.assert_called_once_with(readonly=True)
        self.conn.close.assert_called_once()
        return result

    def test_favorites_rank_by_rate_not_copies_or_one_lucky_game(self):
        result = self.run_tool('get_favorite_cards', [
            history('Smithy', 10, 5, copies=20), history('Moat', 1, 1), history('Witch', 10, 9), history('Chapel', 8, 0)],
            'Chris')
        self.assertLess(result.index('Witch'), result.index('Moat'))
        self.assertLess(result.index('Moat'), result.index('Smithy'))
        self.assertIn('Witch: bought in 9 of 10 (90%) games, 9 copies\n', result)
        self.assertIn('Moat: bought in 1 of 1 (100%) games, 1 copies - few games', result)
        self.assertNotIn('Chapel', result)

    def test_favorites_limit_and_unfinished_flag(self):
        rows = [history(f'Card {n}', 6, n) for n in range(1, 7)]
        self.assertEqual(self.run_tool('get_favorite_cards', rows, 'Chris', limit=2).count('bought in'), 2)
        self.assertFalse(self.cur.execute.call_args.args[1]['include_unfinished'])
        self.run_tool('get_favorite_cards', rows, 'Chris', include_unfinished=True)
        self.assertTrue(self.cur.execute.call_args.args[1]['include_unfinished'])

    def test_unknown_player_and_no_data(self):
        for tool in ('get_favorite_cards', 'get_card_win_rates', 'get_player_strategy'):
            self.assertIn("No registered player matches 'Chirs'", self.run_tool(tool, [], 'Chirs', player=None))
            self.assertTrue(self.run_tool(tool, [], 'Chris').startswith('No '))

    def test_win_rates_compare_bought_and_not_bought(self):
        result = self.run_tool('get_card_win_rates', [history('Witch', 12, 6, wins_with=3, wins_without=1),
                                                      history('Moat', 4, 4, wins_with=1)])
        self.assertIsNone(self.cur.execute.call_args.args[1]['player_id'])
        self.assertIn('all players', result)
        self.assertTrue(any(line.endswith('Witch: won 3 of 6 (50%) when bought, 1 of 6 (17%) when available but not bought')
                            for line in result.splitlines()))
        self.assertIn('no games when available but not bought - few games', result)

    def test_win_rates_minimum_games(self):
        result = self.run_tool('get_card_win_rates', [history('Witch', 9, 5), history('Moat', 9, 2)], min_games=3)
        self.assertIn('Witch', result)
        self.assertNotIn('Moat', result)

    def test_strategy_cutoffs(self):
        for actions, treasures, label in ((1, 3, 'Too few cards recorded'), (0, 5, 'Big Money'), (2, 6, 'Big Money'),
                                          (3, 6, 'Mixed'), (5, 5, 'Mixed'), (6, 4, 'Engine'), (8, 0, 'Engine')):
            self.assertEqual(oracle.classify_strategy(actions, treasures), label, (actions, treasures))

    def test_strategy_summary(self):
        result = self.run_tool('get_player_strategy', [
            card('G-1', 'Gold', 6, 'is_treasure', won=True), card('G-1', 'Witch', 1, won=True, attack=True),
            card('G-1', 'Sword', 1, 'is_treasure', won=True, attack=True),  # a Treasure Attack is not an Action
            card('G-1', 'Estate', kind=None, trashed=2, won=True),
            card('G-2', 'Village', 5), card('G-2', 'Silver', 2, 'is_treasure')], 'Chris')
        self.assertIn('over 2 finished game(s). Few games', result)
        self.assertIn('Big Money: 1 game, won 1 of 1 (100%)', result)
        self.assertIn('Engine: 1 game, won 0 of 1 (0%)', result)
        self.assertIn('G-1: Big Money, won. Added 1 Actions (1 Attacks) and 7 Treasures; trashed 2. Actions: 1 Witch', result)

    def head_to_head(self, rows, player_a='Chris', player_b='Dad', **kwargs):
        players = {'Chris': 'P001', 'CJ': 'P001', 'Dad': 'P002'}
        return self.run_tool('get_head_to_head', rows, player_a, player_b, find=lambda cur, name: players.get(name), **kwargs)

    def test_head_to_head_compares_only_the_two_placements(self):
        result = self.head_to_head([shared(1, 2, 30, 20), shared(2, 4, 25, 10), shared(3, 2, 12, 18),
                                    shared(1, 1, 40, 40), shared(2, 3, 21, 20)], ' Chris ', ' Dad')
        self.assertEqual(result.splitlines(), [
            'Head to head for P001 and P002 over 5 shared finished game(s).',
            '  - P001 finished ahead: 3 of 5 (60%)',
            '  - P002 finished ahead: 1 of 5 (20%)',
            '  - Tied: 1 of 5 (20%)',
            '  - Average score: P001 25.6 VP, P002 21.6 VP (both scores recorded in 5 of 5 games)',
            '  - Average margin: P001 by 4.0 VP',
            'Test games left out: 0.'])
        self.assertEqual(self.cur.execute.call_args.args[1], ('P001', 'P002'))

    def test_head_to_head_flags_small_samples(self):
        result = self.head_to_head([shared(2, 1, 10, 13)] * 4)
        self.assertIn('4 shared finished game(s). Few games, so treat this as tentative.', result)
        self.assertIn('Average margin: P002 by 3.0 VP', result)
        self.assertNotIn('- few games', result)  # the heading already says so

    def test_head_to_head_leaves_out_missing_scores_and_placements(self):
        result = self.head_to_head([shared(1, 2, 30, 20), shared(1, 2, 90, None), shared(2, 1, None, 50),
                                    shared(1, 2), shared(None, None, 20, 30)])
        self.assertIn('P001 finished ahead: 3 of 4 (75%) - few games', result)
        self.assertIn('Placements not recorded for both players: 1 of 5 (20%)', result)
        self.assertIn('P001 25.0 VP, P002 25.0 VP (both scores recorded in 2 of 5 games) - few games', result)
        self.assertIn('Average margin: even', result)
        result = self.head_to_head([shared(1, 2)] * 5)
        self.assertIn('No games with both scores recorded', result)
        self.assertNotIn('Average', result)

    def test_head_to_head_needs_two_known_players_with_shared_games(self):
        for names, message in ((('Chirs', 'Dad'), "No registered player matches 'Chirs'"),
                               (('Chris', 'Dda'), "No registered player matches 'Dda'"),
                               (('Chris', 'CJ'), "'Chris' and 'CJ' are both P001")):
            self.assertIn(message, self.head_to_head([], *names))
            self.cur.execute.assert_not_called()
        self.assertEqual(self.head_to_head([]), 'No finished games found with both P001 and P002.\nTest games left out: 0.')

    def test_card_reports_filter_and_count_test_games(self):
        for tool in ('get_favorite_cards', 'get_card_win_rates'):
            for rows in ([history('Witch', 9, 5)], []):  # also said when nothing else is left to report
                with self.subTest(tool=tool, rows=len(rows)):
                    self.assertTrue(self.run_tool(tool, rows, 'Chris', test_games=3).endswith('\nTest games left out: 3.'))
                    self.assertFalse(self.cur.execute.call_args.args[1]['include_test_games'])
                    result = self.run_tool(tool, rows, 'Chris', test_games=3, include_test_games=True)
                    self.assertTrue(result.endswith('\nTest games included: 3.'))
                    self.assertTrue(self.cur.execute.call_args.args[1]['include_test_games'])

    def test_head_to_head_leaves_out_test_games(self):
        rows = [shared(1, 2, 30, 20), shared(2, 1, 10, 50, test=True)]
        result = self.head_to_head(rows)
        self.assertIn('P001 finished ahead: 1 of 1 (100%)', result)
        self.assertTrue(result.endswith('\nTest games left out: 1.'))
        result = self.head_to_head(rows, include_test_games=True)
        self.assertIn('P001 finished ahead: 1 of 2 (50%)', result)
        self.assertTrue(result.endswith('\nTest games included: 1.'))
        self.assertEqual(self.head_to_head(rows[1:]),
                         'No finished games found with both P001 and P002.\nTest games left out: 1.')

    def test_strategy_leaves_out_test_games_and_counts_each_once(self):
        rows = [card('G-1', 'Village', 6, won=True), card('G-2', 'Gold', 5, 'is_treasure', test=True),
                card('G-2', 'Silver', 1, 'is_treasure', test=True)]
        result = self.run_tool('get_player_strategy', rows, 'Chris')
        self.assertIn('over 1 finished game(s)', result)
        self.assertNotIn('G-2', result)
        self.assertTrue(result.endswith('\nTest games left out: 1.'))
        result = self.run_tool('get_player_strategy', rows, 'Chris', include_test_games=True)
        self.assertIn('over 2 finished game(s)', result)
        self.assertIn('G-2: Big Money', result)
        self.assertTrue(result.endswith('\nTest games included: 1.'))

    def test_every_report_across_games_can_include_test_games(self):
        for tool in ('get_player_stats', 'get_favorite_cards', 'get_card_win_rates', 'get_head_to_head',
                     'get_player_strategy', 'get_card_effects', 'get_repeated_cards'):
            function = getattr(oracle, tool)
            option = inspect.signature(getattr(function, 'fn', function)).parameters['include_test_games']
            self.assertIs(option.default, False, tool)


if __name__ == '__main__':
    unittest.main()
