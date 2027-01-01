"""The simulated games, and recording one through the tracker's tools on a temporary local database."""
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import test_database
from test_recording_tools import oracle

sys.path.insert(0, str(Path(__file__).parents[1] / 'simulator'))
import adventures
import run_batch

BASICS = {'Copper', 'Silver', 'Gold', 'Platinum', 'Estate', 'Duchy', 'Province', 'Colony', 'Curse'}
KINGDOMS = adventures.deal(run_batch.SERIES_SEED, 200)


def play(number):
    return adventures.play((number - 1, KINGDOMS[number - 1], run_batch.SERIES_SEED + number - 1))


class SimulatorTests(unittest.TestCase):
    def test_kingdoms_mix_adventures_with_the_other_sets(self):
        self.assertEqual(KINGDOMS[:20], adventures.deal(run_batch.SERIES_SEED, 200)[:20])
        sets = Counter()
        for game in KINGDOMS:
            # Approaching Army adds an eleventh pile.
            self.assertEqual(len(set(game['kingdom'])), 11 if game['prophecy'] == 'Approaching Army' else 10)
            self.assertIn(sum(card in adventures.AK for card in game['kingdom']), (4, 5))
            sets.update({adventures.CARDS[card]['set'] for card in game['kingdom']})
        self.assertEqual(len(sets), 7)
        self.assertTrue(all(game['col'] for game in KINGDOMS))
        used = {card for game in KINGDOMS for card in game['kingdom'] + game['events']}
        self.assertEqual(set(adventures.AK + adventures.AEV) - used, set())

    def test_games_are_test_games_and_add_up(self):
        for number in range(1, 6):
            game = play(number)
            self.assertIs(game['start']['test_game'], True)
            self.assertIs(game['start']['uses_platinum_colony'], True)
            self.assertIn('SIMULATED', game['start']['notes'])
            self.assertEqual(sorted(game['start']['player_names']), ['P001', 'P002', 'P003', 'P004', 'P005'])
            self.assertEqual(set(game['finish']['final_scores']), set(game['start']['player_names']))

    def test_everyone_gets_the_inherited_card_before_the_first_turn(self):
        number = next(number for number, game in enumerate(KINGDOMS, 1) if 'Inherited' in game['traits'])
        events = [event for name, call in play(number)['calls'] if name == 'log_ordered_events' for event in call['events']]
        given = [event for event in events[:10] if event.get('cause') == 'Inherited']
        self.assertEqual(len(given), 10)

    def test_a_game_that_cannot_end_gets_another_kingdom(self):
        finished = {'t': 20}
        with patch.object(adventures, 'play', side_effect=[None, finished]) as played:
            self.assertIs(run_batch.play(82, KINGDOMS[81]), finished)
        self.assertNotEqual(played.call_args.args[0][1], KINGDOMS[81])

    def test_the_shells_database_is_never_used(self):
        with patch.dict('os.environ', {'DATABASE_URL': 'postgresql://elsewhere/wrong'}):
            with self.assertRaises(run_batch.Problem):
                run_batch.read_database_url(Path('/nonexistent/.env'))


class RecordingTests(test_database.DatabaseTests):
    """Uses the temporary schema of DatabaseTests, without repeating its tests."""

    def setUp(self):
        super().setUp()
        for player in ('P003', 'P004', 'P005'):
            self.run_sql('INSERT INTO players (player_id, first_name) VALUES (%s, %s)', (player, f'Player {player}'))
        known = {name for name, in self.run_sql('SELECT name FROM cards')}
        for index, (name, card) in enumerate(adventures.CARDS.items()):
            if name not in known:
                self.run_sql("""INSERT INTO cards (card_id, name, expansion, cost_coin, plus_coin, is_action, is_treasure, is_victory, is_attack, rules_text)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                             (f'ZZ{index:03}', name, card['set'], card['cost'], card['pc'], card['a'], card['t'], card['v'], card['at'],
                              card.get('kind') or ('Basic Supply' if name in BASICS else None)))
        patcher = patch.object(run_batch, 'oracle', oracle)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_record_check_and_run_again(self):
        job = (1, KINGDOMS[0], oracle.DATABASE_URL)
        number, ok, message = run_batch.run_game(job)
        self.assertTrue(ok, message)
        game_id = message.split()[2].rstrip(':')
        self.assertEqual(self.run_sql('SELECT is_test FROM games WHERE game_id = %s', (game_id,)), [(True,)])
        # Running it again records nothing new.
        count = self.run_sql('SELECT COUNT(*) FROM games')
        self.assertIn(f'already recorded as {game_id}', run_batch.run_game(job)[2])
        self.assertEqual(self.run_sql('SELECT COUNT(*) FROM games'), count)
        # Something missing from the log is noticed.
        self.run_sql("""DELETE FROM gameevents WHERE event_id = (SELECT MIN(event_id) FROM gameevents
                        WHERE game_id = %s AND action_type = 'BUY' AND card_id IN (SELECT card_id FROM cards WHERE is_treasure))""", (game_id,))
        number, ok, message = run_batch.run_game(job)
        self.assertFalse(ok)
        self.assertIn('do not add up', message)
        # An unfinished game is kept and named, and the game is recorded afresh.
        self.run_sql('UPDATE gameplayers SET score = NULL WHERE game_id = %s', (game_id,))
        number, ok, message = run_batch.run_game(job)
        self.assertTrue(ok, message)
        self.assertIn(f'unfinished earlier tries: {game_id}', message)


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(SimulatorTests))
    suite.addTest(RecordingTests('test_record_check_and_run_again'))
    return suite


if __name__ == '__main__':
    unittest.main()
