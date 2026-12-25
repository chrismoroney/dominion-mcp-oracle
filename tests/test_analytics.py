"""Favorite cards, win rates and strategy labels (offline; the SQL itself is not run)."""
import unittest
from unittest.mock import MagicMock, patch
from test_recording_tools import oracle, call


def history(name, available, bought_in, copies=None, wins_with=0, wins_without=0):
    return dict(name=name, available=available, bought_in=bought_in, wins_with=wins_with,
                copies=bought_in if copies is None else copies, wins_without=wins_without)


def card(game, name, added=0, kind='is_action', trashed=0, won=False, attack=False):
    return dict(game_id=game, won=won, name=name, added=added, trashed=trashed, is_attack=attack,
                **{column: column == kind for column in ('is_action', 'is_treasure')})


class AnalyticsTests(unittest.TestCase):
    def run_tool(self, name, rows, *args, player='P001', **kwargs):
        self.conn = MagicMock()
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.cur.fetchall.return_value = rows
        with patch.object(oracle, 'get_db_connection', return_value=self.conn), \
                patch.object(oracle, 'find_registered_player', return_value=player):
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


if __name__ == '__main__':
    unittest.main()
