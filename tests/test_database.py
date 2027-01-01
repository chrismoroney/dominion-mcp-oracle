"""Runs the server's real SQL against Postgres. Skipped unless TEST_DATABASE_URL is set.

Never uses DATABASE_URL, and refuses any database that is not on this machine. Everything happens in a temporary schema that is dropped afterwards.
"""
import os
from pathlib import Path
import re
import unittest
import uuid
from unittest.mock import patch
import psycopg2
from test_recording_tools import oracle, call

TEST_DATABASE_URL = os.environ.get('TEST_DATABASE_URL')
MIGRATIONS = sorted((Path(__file__).parents[1] / 'migrations').glob('*.sql'))

# id, name, cost, plus_coin, type
CARDS = [('I010', 'Lurker', 2, 0, 'action'), ('B022', 'Throne Room', 4, 0, 'action'),
         ('B027', 'Copper', 0, 1, 'treasure'), ('B028', 'Silver', 3, 2, 'treasure'), ('B029', 'Gold', 6, 3, 'treasure'),
         ('P021', 'Platinum', 9, 5, 'treasure'), ('B030', 'Estate', 2, 0, 'victory'), ('P022', 'Colony', 11, 0, 'victory'),
         ('B033', 'Curse', 0, 0, None), ('B021', 'Smithy', 4, 0, 'action'), ('B025', 'Witch', 5, 0, 'action'),
         ('P012', "King's Court", 7, 0, 'action')]


def is_local(host):
    """True for this machine: a socket path, or a loopback name or address."""
    return host.startswith('/') or host in ('localhost', '127.0.0.1', '::1')


class LocalOnlyTests(unittest.TestCase):
    def test_remote_hosts_are_not_local(self):
        for host in ('localhost', '127.0.0.1', '::1', '/tmp'):
            self.assertTrue(is_local(host), host)
        for host in ('ep-example.aws.neon.tech', 'localhost.example.com', '10.0.0.5', ''):
            self.assertFalse(is_local(host), host)


@unittest.skipUnless(TEST_DATABASE_URL, 'TEST_DATABASE_URL is not set')
class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.schema = f'test_{uuid.uuid4().hex}'
        self.db = psycopg2.connect(TEST_DATABASE_URL)
        self.db.autocommit = True
        self.addCleanup(self.db.close)
        # The host actually connected to, so PGHOST and similar settings are covered too.
        if not is_local(self.db.info.host):
            self.fail('TEST_DATABASE_URL must be a database on this machine. Nothing was changed.')
        self.run_sql(f'CREATE SCHEMA {self.schema}')
        self.addCleanup(self.run_sql, f'DROP SCHEMA {self.schema} CASCADE')
        self.run_sql(f'SET search_path TO {self.schema}')
        for migration in MIGRATIONS:
            self.run_sql(migration.read_text())
        for player in (('P001', 'Alice'), ('P002', 'Bob')):
            self.run_sql('INSERT INTO players (player_id, first_name) VALUES (%s, %s)', player)
        for card_id, name, cost, coins, kind in CARDS:
            self.run_sql("""INSERT INTO cards (card_id, name, expansion, cost_coin, plus_coin, is_treasure, is_victory, is_action)
                            VALUES (%s, %s, 'Test', %s, %s, %s, %s, %s)""",
                         (card_id, name, cost, coins, *(kind == k for k in ('treasure', 'victory', 'action'))))
        self.run_sql("UPDATE cards SET rules_text = 'Basic Supply' WHERE name IN ('Copper', 'Silver', 'Gold', 'Estate', 'Curse')")
        self.new_game('G-1')
        url = psycopg2.extensions.make_dsn(TEST_DATABASE_URL, options=f'-c search_path={self.schema}')
        patcher = patch.object(oracle, 'DATABASE_URL', url)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_sql(self, sql, params=None):
        with self.db.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def new_game(self, game_id, kingdom=('B021', 'B025')):
        self.run_sql('INSERT INTO games (game_id) VALUES (%s)', (game_id,))
        for seat, player in enumerate(('P001', 'P002'), start=1):
            self.run_sql('INSERT INTO gameplayers (game_id, player_id, seat_order) VALUES (%s, %s, %s)', (game_id, player, seat))
        for card in kingdom:
            self.run_sql('INSERT INTO gamekingdomcards VALUES (%s, %s)', (game_id, card))

    def events(self, game='G-1'):
        return self.run_sql("""SELECT player_id, active_player_id, turn_number, extra_turn, action_type, card_id, quantity
                               FROM gameevents WHERE game_id = %s ORDER BY event_id""", (game,))

    def event(self, player, action, card, turn=1, quantity=1, game='G-1', **kwargs):
        return call('log_game_event', game, player, turn, action, card, quantity, **kwargs)

    def finish(self, scores=(30, 20), ranks=(1, 2), winner='Alice', game='G-1', **kwargs):
        return call('finish_game', game, winner, dict(zip(('Alice', 'Bob'), scores)),
                    dict(zip(('Alice', 'Bob'), ranks)), **kwargs)

    def test_complete_turn_guesses_platinum(self):
        result = call('log_complete_turn', 'G-1', 'Alice', 1, {'Platinum': 1, 'Gold': 2, 'Copper': 1, 'Estate': 1}, {}, {'Colony': 1})
        self.assertIn('Successfully', result)
        self.assertIn('WARNING', result)
        self.assertEqual([event[4:] for event in self.events()], [
            ('PLAY', 'P021', 1), ('PLAY', 'B029', 2), ('BUY', 'P022', 1), ('CLEANUP', 'B027', 1), ('CLEANUP', 'B030', 1)])
        self.assertEqual(self.run_sql('SELECT SUM(quantity) FROM turnstartinghands'), [(5,)])

    def test_charlatan_makes_curses_treasures_in_a_complete_turn(self):
        self.add_cards('Charlatan')
        hand = {'Copper': 1, 'Curse': 2, 'Estate': 2}
        def turn(number, played, buys):
            result = call('log_complete_turn', 'G-1', 'Alice', number, hand, played, buys)
            self.assertIn('Successfully', result)
            return 'WARNING' in result, [event[4:] for event in self.events() if event[2] == number]
        # Without Charlatan, a Curse is worth nothing.
        self.assertEqual(turn(1, {}, {'Silver': 1}), (True, [
            ('PLAY', 'B027', 1), ('BUY', 'B028', 1), ('CLEANUP', 'B033', 2), ('CLEANUP', 'B030', 2)]))
        call('set_kingdom_cards', 'G-1', ['Charlatan'])
        self.assertEqual(turn(2, {}, {'Silver': 1}), (True, [
            ('PLAY', 'B027', 1), ('PLAY', 'B033', 2), ('BUY', 'B028', 1), ('CLEANUP', 'B030', 2)]))
        # A Curse that was named is a named Treasure, so nothing is guessed.
        self.assertEqual(turn(3, {'Curse': 2}, {'Estate': 1}), (False, [
            ('PLAY', 'B033', 2), ('BUY', 'B030', 1), ('CLEANUP', 'B027', 1), ('CLEANUP', 'B030', 2)]))
        self.assertEqual(turn(4, {'Curse': 0}, {}), (False, [
            ('CLEANUP', 'B027', 1), ('CLEANUP', 'B033', 2), ('CLEANUP', 'B030', 2)]))

    def test_complete_turn_says_when_a_repeated_card_hides_a_leftover_copy(self):
        def turn(number, hand, played, draws):
            result = call('log_complete_turn', 'G-1', 'Alice', number, hand, played, {}, draws)
            self.assertIn('Successfully', result)
            return result
        court = {"King's Court": 1, 'Smithy': 1}
        # Three plays can be one Smithy, with the drawn one left over, so the user has to say.
        result = turn(1, court, {"King's Court": 1, 'Smithy': 3}, ['Smithy', 'Estate'])
        self.assertIn('NOTE: Smithy may have been left in hand without a CLEANUP', result)
        self.assertIn('NOTE', turn(2, {'Throne Room': 1, 'Smithy': 2}, {'Throne Room': 1, 'Smithy': 2}, []))
        # Certain: no second copy, too few or too many plays for one to be left, or nothing that repeats cards.
        self.assertNotIn('NOTE', turn(3, court, {"King's Court": 1, 'Smithy': 3}, ['Estate']))
        self.assertNotIn('NOTE', turn(4, court, {"King's Court": 1, 'Smithy': 4}, ['Smithy']))
        self.assertNotIn('NOTE', turn(5, court, {"King's Court": 1, 'Smithy': 2}, ['Smithy']))
        self.assertNotIn('NOTE', turn(6, {'Smithy': 2}, {'Smithy': 2}, []))
        self.assertNotIn('NOTE', turn(7, {'Throne Room': 2}, {'Throne Room': 2}, []))

    def test_event_on_another_players_extra_turn(self):
        self.assertIn('Successfully', self.event('Bob', 'gain', 'Curses', active_player='Alice', extra_turn=1))
        self.assertEqual(self.events(), [('P002', 'P001', 1, 1, 'GAIN', 'B033', 1)])
        self.assertIn("Player Bob (P002), Turn 1 (extra turn 1, Alice (P001)'s turn):\n  - GAIN: 1x Curse", call('get_turn_log', 'G-1', 1))

    def test_hand_can_be_logged_for_normal_and_extra_turn(self):
        for extra in (0, 1):
            self.assertIn('Successfully', call('log_starting_hand', 'G-1', 'Alice', 1, {'Copper': 5}, extra_turn=extra))
        self.assertIn('Failed', call('log_starting_hand', 'G-1', 'Alice', 1, {'Copper': 5}))

    def test_resend_is_refused_and_bad_batch_saves_nothing(self):
        batch = [oracle.RecordedEvent(action_type='PLAY', card_identifier=card, quantity=1) for card in ('King\u2019s Court', 'Smithy')]
        self.assertIn('Recorded 2', call('log_ordered_events', 'G-1', 'Alice', 1, batch))
        self.assertIn('repeat=True', call('log_ordered_events', 'G-1', 'Alice', 1, batch))
        batch[1].card_identifier = 'Smithee'
        self.assertIn('Failed', call('log_ordered_events', 'G-1', 'Alice', 2, batch))
        self.assertEqual(len(self.events()), 2)

    def test_one_of_several_identical_events_can_be_removed(self):
        for _ in range(3):
            self.event('Alice', 'PLAY', 'Smithy', repeat=True)
        refusal = call('remove_game_event', 'G-1', 'Alice', 1, 'PLAY', 'Smithy', 1)
        ids = [int(value) for value in re.search(r'\(([\d, ]+)\)', refusal)[1].split(', ')]
        self.assertIn('Removed one', call('remove_game_event', 'G-1', 'Alice', 1, 'PLAY', 'Smithy', 1, event_id=ids[1]))
        self.assertEqual(self.run_sql('SELECT event_id FROM gameevents ORDER BY 1'), [(ids[0],), (ids[2],)])

    def test_tiebreak_ignores_extra_turns(self):
        for player, turn, extra in (('Alice', 1, 0), ('Alice', 2, 0), ('Bob', 1, 0), ('Bob', 1, 1), ('Bob', 1, 2)):
            self.event(player, 'BUY', 'Silver', turn=turn, extra_turn=extra)
        self.assertIn('so P002 places higher', self.finish((30, 30)))
        self.assertIn('winner P002', self.finish((30, 30), (2, 1), 'Bob'))
        self.assertEqual(self.run_sql('SELECT winner_id, winning_score FROM games'), [('P002', 30)])

    def test_turn_with_an_empty_hand_counts(self):
        for player, turn in (('Alice', 1), ('Bob', 1), ('Alice', 2)):
            self.event(player, 'BUY', 'Silver', turn=turn)
        for result in (call('log_starting_hand', 'G-1', 'Bob', 2, {}), call('log_starting_hand', 'G-1', 'Bob', 2, {'Copper': 0}),
                       call('log_complete_turn', 'G-1', 'Bob', 2, {}, {}, {})):
            self.assertIn('P002 had no cards in hand', result)
            self.assertNotIn('logged', result)
        self.assertNotIn('Nothing recorded', call('get_turn_log', 'G-1', 2))
        self.event('Alice', 'BUY', 'Silver', turn=3)
        self.assertIn('Nothing recorded for the turn of Bob (P002)', call('get_turn_log', 'G-1', 2))
        self.assertNotIn('Nothing recorded', call('get_turn_log', 'G-1', 1))
        self.event('Bob', 'BUY', 'Silver', turn=3)
        self.assertIn('with 3 and 3 turns, so they share', self.finish((30, 30), (2, 1), 'Bob'))
        self.assertIn('shared win', self.finish((30, 30), (1, 1), None))

    def test_extra_turn_with_an_empty_hand_is_shown(self):
        self.add_cards('Outpost', 'Wharf')
        self.add_cards('Journey', rules_text='Event')
        self.event('Alice', 'BUY', 'Journey')
        self.event('Alice', 'STAY_IN_PLAY', 'Wharf')
        self.assertIn('shows this extra turn', call('log_starting_hand', 'G-1', 'Alice', 1, {}, extra_turn=1))
        missing = 'Nothing recorded for the extra turn (from Journey, Mission or Outpost) of '
        self.assertNotIn('Nothing recorded', call('get_turn_log', 'G-1', 1))  # it may still be going on
        self.event('Bob', 'PLAY', 'Outpost')
        self.assertIn(missing + 'Alice (P001):', call('get_turn_log', 'G-1', 1))
        self.event('Alice', 'PLAY', 'Copper', turn=2)
        self.assertIn(missing + 'Alice (P001), Bob (P002):', call('get_turn_log', 'G-1', 1))
        self.assertNotIn('Still in play', call('get_turn_log', 'G-1', 2))
        # Once something is recorded for the extra turn, it is an ordinary one again.
        self.event('Alice', 'STAY_IN_PLAY', 'Wharf', extra_turn=1)
        self.assertIn(missing + 'Bob (P002):', call('get_turn_log', 'G-1', 1))
        self.assertIn('Turn 1 (extra turn 1): 1x Wharf', call('get_turn_log', 'G-1', 1))
        self.assertIn('Alice (P001), Turn 2: 1x Wharf', call('get_turn_log', 'G-1', 2))
        self.event('Bob', 'BUY', 'Silver', turn=2)
        self.assertIn('with 2 and 2 turns', self.finish((30, 30)))  # extra turns still do not count

    def test_attack_owner_after_an_empty_extra_turn(self):
        self.attackers('Frigate')
        self.add_cards('Journey', rules_text='Event')
        self.event('Alice', 'BUY', 'Journey')
        self.event('Alice', 'STAY_IN_PLAY', 'Frigate')
        self.event('Bob', 'DISCARD', 'Copper', from_zone='HAND', cause='Frigate')
        self.assertEqual(self.owners(), [None])

    def test_extra_turn_with_only_a_starting_hand(self):
        """Nothing stayed in play after it, but the hand shows that the turn was recorded."""
        self.attackers('Outpost')
        for card in ('Outpost', 'Corsair'):
            self.event('Alice', 'PLAY', card)
            self.event('Alice', 'STAY_IN_PLAY', card)
        call('log_starting_hand', 'G-1', 'Alice', 1, {'Estate': 3}, extra_turn=1)
        self.event('Bob', 'TRASH', 'Silver', from_zone='IN_PLAY', cause='Corsair')
        self.assertEqual(self.owners(), [None])
        self.event('Alice', 'BUY', 'Silver', turn=2)
        self.assertNotIn('Still in play', call('get_turn_log', 'G-1', 2))
        self.assertNotIn('Nothing recorded for the extra turn', call('get_turn_log', 'G-1', 1))

    def test_lighthouse_is_gone_after_an_empty_extra_turn(self):
        for outpost, owner in ((False, None), (True, 'P002')):
            with self.subTest(outpost=outpost):
                if not outpost:
                    self.attackers('Lighthouse', 'Outpost')
                self.run_sql('DELETE FROM gameevents')
                if outpost:
                    self.event('Alice', 'PLAY', 'Outpost')
                self.event('Alice', 'STAY_IN_PLAY', 'Lighthouse')
                self.event('Bob', 'PLAY', 'Corsair')
                self.event('Bob', 'STAY_IN_PLAY', 'Corsair')
                self.event('Alice', 'TRASH', 'Silver', turn=2, from_zone='IN_PLAY', cause='Corsair')
                self.assertEqual(self.owners(), [owner])

    def test_later_seat_without_the_last_turn_had_one_fewer(self):
        for player, turn in (('Alice', 1), ('Alice', 2), ('Bob', 2), ('Alice', 3)):
            self.event(player, 'BUY', 'Silver', turn=turn)
        self.assertIn('with 2 and 3 turns, so P002 places higher', self.finish((30, 30)))

    def test_shared_win_and_finished_game(self):
        self.assertIn('shared win', self.finish((30, 30), (1, 1), None, turns_taken={'Alice': 9, 'Bob': 9}))
        self.assertEqual(self.run_sql('SELECT winner_id, winning_score FROM games'), [(None, 30)])
        self.assertIn('already finished', self.event('Alice', 'BUY', 'Silver'))
        self.assertIn('Successfully', self.event('Alice', 'BUY', 'Silver', correction=True))

    def test_final_decks(self):
        self.event('Bob', 'GAIN', 'Curse', active_player='Alice')
        self.event('Bob', 'TRASH', 'Estate', quantity=3)
        result = self.finish(final_decks={'Alice': {'Coppers': 7}})
        self.assertIn('- P002: 7 Copper, 1 Curse', result)
        self.assertEqual(self.run_sql('SELECT player_id, card_id, count FROM finaldeckcomposition'), [('P001', 'B027', 7)])

    def test_origins_are_saved_shown_and_optional(self):
        def play(card, **origin):
            return oracle.RecordedEvent(action_type='PLAY', card_identifier=card, quantity=1, **origin)
        batch = [play('Throne Room'), play('Smithy', from_zone='hand', cause='Throne Room'),
                 play('Smithy', from_zone='in play', cause='throne rooms')]
        self.assertIn('Recorded 3', call('log_ordered_events', 'G-1', 'Alice', 1, batch))
        self.assertIn('repeat=True', call('log_ordered_events', 'G-1', 'Alice', 1, batch))
        self.assertIn('Successfully', self.event('Alice', 'PLAY', 'Smithy', from_zone='DISCARD', cause='Throne Room'))
        self.assertEqual(self.run_sql('SELECT from_zone, cause_card_id FROM gameevents ORDER BY event_id'),
                         [(None, None), ('HAND', 'B022'), ('IN_PLAY', 'B022'), ('DISCARD', 'B022')])
        log = call('get_turn_log', 'G-1', 1)
        self.assertRegex(log, r'PLAY: 1x Throne Room \[')
        self.assertIn('PLAY: 1x Smithy (from in play, because of Throne Room) [', log)

    def test_destinations(self):
        def gain(**details):
            return oracle.RecordedEvent(action_type='GAIN', card_identifier='Silver', quantity=1, **details)
        self.assertIn('Recorded 2', call('log_ordered_events', 'G-1', 'Alice', 1, [gain(to_zone='hand', cause='Smithy'), gain()]))
        self.assertIn('Successfully', self.event('Alice', 'GAIN', 'Silver', from_zone='SUPPLY', to_zone='top of deck'))
        self.assertIn('Successfully', self.event('Alice', 'GAIN', 'Silver', from_zone='SUPPLY', to_zone='deck bottom'))
        self.assertIn('resend', self.event('Alice', 'GAIN', 'Silver', from_zone='SUPPLY', to_zone='DECK_BOTTOM'))
        self.assertEqual([row[0] for row in self.run_sql('SELECT to_zone FROM gameevents ORDER BY event_id')],
                         ['HAND', None, 'DECK_TOP', 'DECK_BOTTOM'])
        log = call('get_turn_log', 'G-1', 1)
        self.assertIn('GAIN: 1x Silver (to hand, because of Smithy) [', log)
        self.assertIn('GAIN: 1x Silver (from supply, to deck bottom) [', log)
        self.assertIn("Unknown to_zone 'supply'", self.event('Alice', 'GAIN', 'Silver', to_zone='supply'))
        with self.assertRaises(psycopg2.IntegrityError):
            self.run_sql("UPDATE gameevents SET to_zone = 'SUPPLY'")
        self.assertIn('- P001: 7 Copper, 4 Silver, 3 Estate', self.finish())

    def test_bad_origins_save_nothing(self):
        self.assertIn("Unknown from_zone 'pocket'", self.event('Alice', 'PLAY', 'Smithy', from_zone='pocket'))
        self.assertIn('Failed', self.event('Alice', 'PLAY', 'Smithy', cause='Thrown Rune'))
        self.assertEqual(self.events(), [])
        with self.assertRaises(psycopg2.IntegrityError):
            self.run_sql("INSERT INTO gameevents (game_id, player_id, turn_number, action_type, from_zone) VALUES ('G-1', 'P001', 1, 'PLAY', 'hand')")

    def test_card_trashed_from_the_supply_was_never_owned(self):
        self.event('Alice', 'TRASH', 'Witch', from_zone='SUPPLY', cause='Lurker')
        self.event('Alice', 'GAIN', 'Witch', from_zone='TRASH', cause='Lurker')
        self.event('Alice', 'TRASH', 'Estate', from_zone='HAND')
        self.assertIn('- P001: 1 Witch, 7 Copper, 2 Estate', self.finish())
        self.assertIn('trashed 1.', call('get_player_strategy', 'Alice'))

    def test_loot_and_cards_trashed_when_gained(self):
        self.add_cards('Looting', rules_text='Event')
        self.add_cards('Sword', rules_text='Loot')
        self.add_cards('Watchtower')
        self.event('Alice', 'GAIN', 'Sword', from_zone='non-supply', cause='Looting')
        self.event('Alice', 'GAIN', 'Curse', active_player='Bob', from_zone='SUPPLY', cause='Witch')
        self.event('Alice', 'TRASH', 'Curse', active_player='Bob', from_zone='DISCARD', cause='Watchtower')
        self.assertEqual([row[0] for row in self.run_sql('SELECT from_zone FROM gameevents ORDER BY event_id')],
                         ['NON_SUPPLY', 'SUPPLY', 'DISCARD'])
        self.assertIn('- P001: 7 Copper, 3 Estate, 1 Sword', self.finish())

    def masquerade(self, passes, player='Alice', turn=1, **kwargs):
        return call('log_masquerade', 'G-1', player, turn, passes, **kwargs)

    def test_masquerade_moves_cards_to_the_left(self):
        self.add_cards('Masquerade')
        self.run_sql("INSERT INTO players (player_id, first_name) VALUES ('P003', 'Cat')")
        self.run_sql("INSERT INTO gameplayers (game_id, player_id, seat_order) VALUES ('G-1', 'P003', 3)")
        passes = {'Cat': 'Silver', 'Alice': 'Estate', 'Bob': 'Copper'}  # the order given does not matter
        self.event('Cat', 'GAIN', 'Silver')
        self.assertIn('P001 passed Estate to P002, P002 passed Copper to P003, P003 passed Silver to P001',
                      self.masquerade(passes, 'Bob', turn=2))
        self.assertEqual(self.events()[1:], [(player, 'P002', 2, 0, action, card, 1) for player, action, card in (
            ('P001', 'PASS', 'B030'), ('P002', 'PASS', 'B027'), ('P003', 'PASS', 'B028'),
            ('P002', 'RECEIVE', 'B030'), ('P003', 'RECEIVE', 'B027'), ('P001', 'RECEIVE', 'B028'))])
        self.assertIn('resend', self.masquerade(passes, 'Bob', turn=2))
        self.assertIn('RECEIVE: 1x Silver (to hand, because of Masquerade)', call('get_turn_log', 'G-1', 2))
        # Bob has no cards in hand, so Alice passes to Cat.
        self.assertIn('P001 passed Copper to P003, P003 passed Curse to P001',
                      self.masquerade({'Alice': 'Copper', 'Bob': None, 'Cat': 'Curse'}, turn=3))
        self.event('Cat', 'GAIN', 'Curse', turn=1)
        result = call('finish_game', 'G-1', 'Bob', {'Alice': 1, 'Bob': 4, 'Cat': 3}, {'Alice': 3, 'Bob': 1, 'Cat': 2})
        for deck in ('P001: 6 Copper, 1 Silver, 2 Estate, 1 Curse', 'P002: 6 Copper, 4 Estate', 'P003: 9 Copper, 3 Estate'):
            self.assertIn(deck, result)
        self.assertNotIn('WARNING', result)

    def test_masquerade_refuses_incomplete_passes(self):
        self.add_cards('Masquerade')
        for passes, message in (({'Alice': 'Estate'}, 'Say what every player passed'),
                                ({'Alice': 'Estate', 'Bob': 'Estat'}, 'no registered coded ID'),
                                ({'Alice': 'Estate', 'Bob': None}, 'Nothing recorded'),
                                ({'Alice': 'Estate', 'P001': 'Copper', 'Bob': 'Copper'}, 'Multiple identifiers')):
            self.assertIn(message, self.masquerade(passes))
        self.run_sql('UPDATE gameplayers SET seat_order = NULL')
        self.assertIn('no recorded seating order', self.masquerade({'Alice': 'Estate', 'Bob': 'Copper'}))
        self.assertEqual(self.events(), [])

    def test_cards_left_in_play(self):
        self.add_cards('Wharf', 'Outpost', 'Pirate')
        self.event('Alice', 'STAY_IN_PLAY', 'Wharf')
        self.event('Alice', 'stay in play', 'Outpost')
        self.event('Bob', 'BUY', 'Gold')
        self.event('Alice', 'DRAW', 'Copper', quantity=2, extra_turn=1, cause='Wharf')
        self.event('Alice', 'STAY_IN_PLAY', 'Pirate', active_player='Bob')
        self.event('Alice', 'DRAW', 'Copper', turn=2)
        self.event('Bob', 'BUY', 'Gold', turn=2)
        self.event('Alice', 'BUY', 'Gold', turn=3)
        first, second, third = (call('get_turn_log', 'G-1', turn) for turn in (1, 2, 3))
        self.assertEqual(first.count('Still in play'), 1)
        self.assertIn('extra turn 1): 1x Outpost, 1x Wharf', first)
        self.assertIn('Still in play from before Alice (P001), Turn 2: 1x Pirate\n', second)
        self.assertNotIn('Still in play', third)
        self.assertIn('- P001: 7 Copper, 1 Gold, 3 Estate', self.finish())

    def test_cards_left_in_play_ignores_older_turns(self):
        self.add_cards('Wharf', 'Pirate')
        self.event('Alice', 'STAY_IN_PLAY', 'Wharf')
        self.event('Alice', 'STAY_IN_PLAY', 'Pirate', turn=4, active_player='Bob')
        self.event('Alice', 'BUY', 'Gold', turn=5)
        log = call('get_turn_log', 'G-1', 5)
        self.assertIn('Turn 5: 1x Pirate\n', log)
        self.assertNotIn('Wharf', log)

    def test_one_sided_pass_is_refused(self):
        for action in ('PASS', 'receive'):
            self.assertIn('Use log_masquerade', self.event('Alice', action, 'Estate'))
            batch = [oracle.RecordedEvent(action_type=kind, card_identifier='Estate', quantity=1) for kind in ('PLAY', action)]
            self.assertIn('Use log_masquerade', call('log_ordered_events', 'G-1', 'Alice', 1, batch))
        self.assertEqual(self.events(), [])
        self.assertIn('Successfully', self.event('Alice', 'PASS', 'Estate', correction=True))
        self.assertIn('Successfully', self.event('Bob', 'RECEIVE', 'Estate', active_player='Alice', correction=True))

    def test_mats_still_belong_to_the_player(self):
        self.add_cards('Island', victory=True)
        self.event('Alice', 'GAIN', 'Island')
        self.event('Alice', 'SET_ASIDE', 'Island', from_zone='IN_PLAY', cause='Island')
        self.event('Alice', 'SET_ASIDE', 'Estate', from_zone='HAND', cause='Island')
        result = self.finish((5, 3))
        self.assertIn('- P001: 7 Copper, 3 Estate, 1 Island', result)
        self.assertNotIn('WARNING', result)

    def test_card_gained_with_blockade_is_in_the_deck(self):
        self.add_cards('Blockade')
        self.add_cards('Island', victory=True)
        self.assertIn('Failed', self.event('Alice', 'SET_ASIDE', 'Island', from_zone='SUPPLY', cause='Blockade'))
        self.event('Alice', 'GAIN', 'Island', from_zone='SUPPLY', to_zone='SET_ASIDE', cause='Blockade')
        self.event('Alice', 'DRAW', 'Island', turn=2, from_zone='SET_ASIDE', cause='Blockade')
        result = self.finish((5, 3))
        self.assertIn('- P001: 7 Copper, 3 Estate, 1 Island', result)
        self.assertNotIn('WARNING', result)

    def test_card_effects_on_other_players_turns(self):
        self.add_cards('Monkey', 'Corsair', 'Blockade', 'Moat')
        self.event('Bob', 'REVEAL', 'Moat', active_player='Alice', cause='Moat')
        self.event('Bob', 'DRAW', 'Copper', active_player='Alice', cause='Monkey')
        self.event('Alice', 'TRASH', 'Gold', cause='Corsair')
        self.event('Alice', 'GAIN', 'Curse', cause='Blockade')
        self.event('Alice', 'GAIN', 'Silver', to_zone='SET_ASIDE', cause='Blockade')
        alice, bob = call('get_card_effects', 'Alice'), call('get_card_effects', 'Bob')
        self.assertNotIn('Monkey', alice)
        self.assertNotIn('Moat', alice)
        self.assertIn('Moat:\n  - self: REVEAL 1x Moat', bob)
        self.assertIn("Corsair:\n  - self, from an opponent's copy: TRASH 1x Gold", alice)
        self.assertIn("self, from an opponent's copy: GAIN 1x Curse", alice)
        self.assertIn('  - self: GAIN 1x Silver', alice)
        self.assertIn('Monkey:\n  - self: DRAW 1x Copper', bob)
        self.assertNotIn('Corsair', bob)

    def attackers(self, *cards):
        """Carol joins as the third player."""
        self.add_cards('Corsair', 'Blockade', *cards)
        self.run_sql("INSERT INTO players (player_id, first_name) VALUES ('P003', 'Carol')")
        self.run_sql("INSERT INTO gameplayers (game_id, player_id, seat_order) VALUES ('G-1', 'P003', 3)")

    def owners(self):
        return [row[0] for row in self.run_sql('SELECT cause_player_id FROM gameevents WHERE cause_card_id IS NOT NULL ORDER BY event_id')]

    def test_attack_owner_is_filled_in_only_when_certain(self):
        self.attackers()
        hit = dict(from_zone='IN_PLAY', cause='Corsair')
        self.assertIn('no opponent has one recorded', self.event('Alice', 'TRASH', 'Gold', **hit))
        self.event('Alice', 'STAY_IN_PLAY', 'Corsair')  # her own never hurts her
        self.assertIn("Saved as Alice (P001)'s Corsair", self.event('Bob', 'TRASH', 'Gold', **hit))
        self.event('Bob', 'STAY_IN_PLAY', 'Corsair')
        self.assertIn('Alice (P001) and Bob (P002) each have one', self.event('Carol', 'TRASH', 'Gold', **hit))
        self.assertIn("Saved as Bob (P002)'s", self.event('Alice', 'TRASH', 'Gold', turn=2, **hit))
        self.event('Alice', 'BUY', 'Silver', turn=2)  # her Corsair was discarded
        self.assertNotIn('Saved', self.event('Bob', 'TRASH', 'Gold', turn=2, **hit))
        self.event('Bob', 'STAY_IN_PLAY', 'Corsair', turn=2, extra_turn=1)
        batch = [oracle.RecordedEvent(action_type='TRASH', card_identifier='Silver', quantity=1, **hit)]
        self.assertIn("Saved as Bob (P002)'s", call('log_ordered_events', 'G-1', 'Carol', 2, batch))
        self.event('Bob', 'BUY', 'Silver', turn=2, extra_turn=2)
        self.assertIn('no opponent', call('log_ordered_events', 'G-1', 'Carol', 2, batch, repeat=True))
        self.assertEqual(self.owners(), [None, 'P001', None, 'P002', None, 'P002', None])

    def test_shared_corsair_is_shown_for_both(self):
        self.attackers('Moat', 'Lighthouse')
        hit = dict(from_zone='IN_PLAY', cause='Corsair')
        for turn in (1, 2, 3):
            for owner in ('Alice', 'Bob'):
                self.event(owner, 'PLAY', 'Corsair', turn=turn)
                if (turn, owner) == (2, 'Alice'):
                    self.event('Carol', 'REVEAL', 'Moat', turn=2, active_player='Alice')
                self.event(owner, 'STAY_IN_PLAY', 'Corsair', turn=turn)
            if turn == 1:
                self.assertIn("shown as either's", self.event('Carol', 'TRASH', 'Gold', **hit))
                self.assertIn('looks like a resend', self.event('Carol', 'TRASH', 'Gold', **hit))
            elif turn == 2:
                # Only Bob's affected her. Her Lighthouse then blocks both on turn 3.
                self.assertIn("Saved as Bob (P002)'s", self.event('Carol', 'TRASH', 'Gold', turn=2, **hit))
                self.assertIn('looks like a resend', self.event('Carol', 'TRASH', 'Gold', turn=2, **hit))
                self.event('Carol', 'STAY_IN_PLAY', 'Lighthouse', turn=2)
        self.assertIn('no opponent', self.event('Carol', 'TRASH', 'Silver', turn=3, **hit))
        self.assertEqual(self.owners(), [None, 'P002', None])
        self.assertIn("because of Alice's or Bob's Corsair", call('get_turn_log', 'G-1', 1))
        self.assertIn('because of Corsair', call('get_turn_log', 'G-1', 3))
        shared = "  - opponents, from this or another player's copy: TRASH 1x Gold in 1 game"
        self.assertEqual(call('get_card_effects', 'Alice').split('\n')[1:-1], ['Corsair:', shared])
        self.assertEqual(call('get_card_effects', 'Bob').split('\n')[1:-1], ['Corsair:', '  - opponents: TRASH 1x Gold in 1 game', shared])
        self.assertNotIn('this or another', call('get_card_effects', 'Carol'))
        self.run_sql('UPDATE games SET is_test = TRUE')
        for player in ('Alice', 'Bob'):  # for Alice, this shared hit is all there is
            self.assertEqual(call('get_card_effects', player),
                             'No events with a recorded cause found for '
                             f"{'P001' if player == 'Alice' else 'P002'}.\nTest games left out: 1.")
            self.assertIn(shared + '\nTest games included: 1.', call('get_card_effects', player, include_test_games=True))
        self.run_sql('UPDATE games SET is_test = FALSE')
        event = self.run_sql("SELECT event_id FROM gameevents WHERE action_type = 'TRASH' ORDER BY 1")[0][0]
        call('set_attack_owner', 'G-1', event, 'Alice')
        self.assertEqual(call('get_card_effects', 'Alice').split('\n')[1:-1], ['Corsair:', '  - opponents: TRASH 1x Gold in 1 game'])

    def test_blockade_owner_follows_the_card_set_aside(self):
        self.attackers()
        def curses(alice, bob, *events, separately=False):
            """Owners of Carol's Curses when Alice's and Bob's Blockades set these cards aside (None: not recorded)."""
            self.run_sql('DELETE FROM gameevents')
            for owner, card in (('Alice', alice), ('Bob', bob)):
                if card:
                    self.event(owner, 'GAIN', card, to_zone='SET_ASIDE', cause='Blockade')
                self.event(owner, 'STAY_IN_PLAY', 'Blockade')
            batch = [oracle.RecordedEvent(action_type='GAIN' if card == 'Curse' else 'BUY', card_identifier=card, quantity=quantity,
                                          cause='Blockade' if card == 'Curse' else None) for card, quantity in events]
            for part in ([[event] for event in batch] if separately else [batch]):
                self.last = call('log_ordered_events', 'G-1', 'Carol', 1, part, repeat=True)
                self.assertNotIn('Failed', self.last)
            return [row[0] for row in self.run_sql("SELECT cause_player_id FROM gameevents WHERE player_id = 'P003' "
                                                   "AND cause_card_id IS NOT NULL ORDER BY event_id")]
        curse = ('Curse', 1)
        for separately in (False, True):
            self.assertEqual(curses('Silver', 'Smithy', ('Smithy', 1), curse, separately=separately), ['P002'])
            self.assertIn('going by the cards the Blockades set aside', self.last)
            self.assertEqual(curses('Silver', 'Smithy', ('Smithy', 1), curse, ('Silver', 1), curse, separately=separately), ['P002', 'P001'])
            self.assertEqual(sorted(curses('Silver', 'Smithy', ('Smithy', 1), ('Silver', 1), curse, curse)), ['P001', 'P002'])
            # Both set aside a Silver: one Curse each, but a single Curse can be either's.
            self.assertEqual(curses('Silver', 'Silver', ('Silver', 1), curse, curse, separately=separately), ['P001', 'P002'])
            self.assertEqual(curses('Silver', 'Silver', ('Silver', 1), curse, separately=separately), [None])
            self.assertIn("because of Alice's or Bob's Blockade", call('get_turn_log', 'G-1', 1))
            self.assertEqual(curses('Silver', 'Silver', ('Silver', 1), ('Curse', 2), separately=separately), ['P001', 'P002'])
            self.assertEqual(curses('Silver', 'Smithy', ('Silver', 2), ('Curse', 2), separately=separately), ['P001', 'P001'])
        # Two Silvers give each of them one Curse per Silver; if the Curses run out, the last one is unclear.
        silver = ('Silver', 1)
        self.assertEqual(curses('Silver', 'Silver', silver, curse, curse, silver, curse, curse), ['P001', 'P002'] * 2)
        self.assertEqual(curses('Silver', 'Silver', silver, curse, curse, silver, curse), ['P001', 'P002', None])
        self.assertEqual(curses('Silver', None, ('Silver', 1), curse), ['P001'])
        self.assertEqual(curses('Silver', None, ('Smithy', 1), curse), ['P002'])
        self.assertEqual(curses('Silver', 'Smithy', curse), [None])  # what she gained is not recorded
        # One Curse for two different gains: the gain right before it decides, otherwise it is unclear.
        self.assertEqual(curses('Silver', 'Smithy', ('Silver', 1), ('Smithy', 1), curse), ['P002'])

    def test_reported_attack_owner(self):
        self.attackers('Watchtower')
        curse = dict(from_zone='SUPPLY', cause='Blockade')
        self.assertNotIn('NOTE', self.event('Alice', 'GAIN', 'Curse', cause_player='carol', **curse))
        for refused, result in ((' own Blockade', self.event('Alice', 'GAIN', 'Curse', turn=2, cause_player='Alice', **curse)),
                                ('not a player', self.event('Alice', 'GAIN', 'Curse', turn=2, cause_player='Zed', **curse)),
                                ('only for', self.event('Bob', 'GAIN', 'Curse', active_player='Alice', cause='Witch', cause_player='Alice')),
                                ('only for', self.event('Alice', 'BUY', 'Gold', cause_player='Bob'))):
            self.assertIn('Failed', result)
            self.assertIn(refused, result)
        for ordinary in (self.event('Alice', 'GAIN', 'Silver', to_zone='SET_ASIDE', cause='Blockade'),
                         self.event('Alice', 'TRASH', 'Curse', from_zone='DISCARD', cause='Watchtower')):
            self.assertNotIn('NOTE', ordinary)
        self.assertEqual(self.owners(), ['P003', None, None])
        self.assertIn("GAIN: 1x Curse (from supply, because of Carol's Blockade)", call('get_turn_log', 'G-1', 1))
        self.assertIn("  - self, from Carol's copy: GAIN 1x Curse", call('get_card_effects', 'Alice'))
        self.assertEqual(call('get_card_effects', 'Carol').split('\n')[1:-1], ['Blockade:', '  - opponents: GAIN 1x Curse in 1 game'])
        self.assertIn('No events', call('get_card_effects', 'Bob'))

    def test_attack_owner_can_be_corrected(self):
        self.attackers()
        self.event('Alice', 'TRASH', 'Gold', cause='Corsair')
        self.event('Alice', 'BUY', 'Gold')
        hit, buy = (row[0] for row in self.run_sql('SELECT event_id FROM gameevents ORDER BY 1'))
        self.assertIn("because of P002's Corsair", call('set_attack_owner', 'G-1', hit, 'Bob'))
        for refused in (call('set_attack_owner', 'G-1', hit, 'Alice'), call('set_attack_owner', 'G-1', hit, 'Zed'),
                        call('set_attack_owner', 'G-1', buy, 'Bob'), call('set_attack_owner', 'G-2', hit, 'Bob')):
            self.assertIn('Failed', refused)
        self.assertEqual(self.owners(), ['P002'])
        self.assertIn('not recorded', call('set_attack_owner', 'G-1', hit, None))
        self.assertEqual(self.owners(), [None])

    def test_plunder_effects_belong_to_the_right_player(self):
        self.add_cards('Cutthroat', 'Search', 'Siren', 'Doubloons', 'Sword')
        self.add_cards('Cursed', rules_text='Trait')
        for card, cause in (('Sword', 'Cutthroat'), ('Sword', 'Search'), ('Gold', 'Doubloons'), ('Sword', 'Cursed')):
            self.event('Bob', 'GAIN', card, active_player='Alice', cause=cause)
        self.event('Bob', 'TRASH', 'Search', active_player='Alice', from_zone='IN_PLAY', cause='Search')
        self.event('Bob', 'TRASH', 'Smithy', active_player='Alice', cause='Siren')
        self.assertIn('No events', call('get_card_effects', 'Alice'))
        self.event('Bob', 'DISCARD', 'Copper', active_player='Alice', cause='Cutthroat')
        self.event('Bob', 'GAIN', 'Curse', active_player='Alice', cause='Siren')
        self.assertEqual(call('get_card_effects', 'Alice').split('\n')[1:-1], [
            'Cutthroat:', '  - opponents: DISCARD 1x Copper in 1 game', 'Siren:', '  - opponents: GAIN 1x Curse in 1 game'])
        self.assertEqual(call('get_card_effects', 'Bob').split('\n')[1:-1], [
            'Cursed (Trait):', '  - self: GAIN 1x Sword in 1 game', 'Cutthroat:', '  - self: GAIN 1x Sword in 1 game',
            'Doubloons:', '  - self: GAIN 1x Gold in 1 game', 'Search:', '  - self: GAIN 1x Sword in 1 game',
            '  - self: TRASH 1x Search in 1 game', 'Siren:', '  - self: TRASH 1x Smithy in 1 game'])

    def test_frigate_owner(self):
        self.attackers('Frigate')
        hit = dict(from_zone='HAND', cause='Frigate')
        self.event('Alice', 'STAY_IN_PLAY', 'Frigate')
        self.assertIn("Saved as Alice (P001)'s Frigate", self.event('Bob', 'DISCARD', 'Copper', **hit))
        self.event('Bob', 'PLAY', 'Frigate')
        # Carol plays a Reaction on Bob's turn, with both Frigates out; then only Bob's is left on Alice's turn.
        self.assertIn('Alice (P001) and Bob (P002) each have one', self.event('Carol', 'DISCARD', 'Copper', active_player='Bob', **hit))
        self.event('Bob', 'STAY_IN_PLAY', 'Frigate')
        self.assertIn("Saved as Bob (P002)'s", self.event('Carol', 'DISCARD', 'Copper', turn=2, active_player='Alice', **hit))
        self.assertEqual(self.owners(), ['P001', None, 'P002'])
        self.assertIn("self, from Alice's copy: DISCARD 1x Copper", call('get_card_effects', 'Bob'))
        self.assertIn('  - opponents: DISCARD 1x Copper', call('get_card_effects', 'Alice'))
        self.assertIn("self, from an opponent's copy: DISCARD 1x Copper", call('get_card_effects', 'Carol'))

    def test_cards_that_left_play_on_another_turn_are_not_shown(self):
        self.add_cards('Search', 'Cutthroat', 'Wharf', 'Sword')
        self.event('Alice', 'STAY_IN_PLAY', 'Search', quantity=2)
        self.event('Alice', 'STAY_IN_PLAY', 'Cutthroat')
        self.event('Alice', 'STAY_IN_PLAY', 'Wharf')
        self.event('Alice', 'PLAY', 'Copper', turn=2)
        left = lambda: next(line for line in call('get_turn_log', 'G-1', 2).split('\n') if 'Still in play' in line)
        self.assertIn('1x Cutthroat, 2x Search, 1x Wharf', left())
        self.event('Alice', 'TRASH', 'Search', active_player='Bob', from_zone='IN_PLAY', cause='Search')
        self.event('Alice', 'GAIN', 'Sword', active_player='Bob', cause='Cutthroat')
        self.assertTrue(left().endswith(': 1x Search, 1x Wharf'), left())

    def test_secluded_shrine_leaves_play_when_its_owner_gains_a_treasure(self):
        self.add_cards('Secluded Shrine', 'Wharf', 'Charlatan')
        self.event('Alice', 'BUY', 'Gold')  # on her own turn, before the Shrines were played
        self.event('Alice', 'STAY_IN_PLAY', 'Secluded Shrine', quantity=2)
        self.event('Alice', 'STAY_IN_PLAY', 'Wharf')
        self.event('Alice', 'PLAY', 'Copper', turn=2)
        left = lambda: next(line for line in call('get_turn_log', 'G-1', 2).split('\n') if 'Still in play' in line)
        self.event('Bob', 'GAIN', 'Silver')
        self.event('Alice', 'GAIN', 'Curse', active_player='Bob')
        self.event('Alice', 'GAIN', 'Smithy', active_player='Bob')
        self.assertTrue(left().endswith(': 2x Secluded Shrine, 1x Wharf'), left())
        call('set_kingdom_cards', 'G-1', ['Charlatan'])  # makes the Curse a Treasure
        self.assertTrue(left().endswith(': 1x Wharf'), left())
        call('set_kingdom_cards', 'G-1', ['Smithy'], replace=True)
        self.assertIn('Secluded Shrine', left())
        self.event('Alice', 'GAIN', 'Silver', active_player='Bob')
        self.assertTrue(left().endswith(': 1x Wharf'), left())

    def test_throne_room_leaves_play_with_the_card_it_played(self):
        self.add_cards('Secluded Shrine', 'Wharf', 'Search', 'Flagship', "King's Cache", 'Cage')
        def left(*played, stayed, gone=(), turns=1):
            """What is still in play for Alice after these (card, zone, cause) plays, STAY_IN_PLAY for some, and Bob's turn."""
            self.run_sql('DELETE FROM gameevents')
            for card, zone, cause in played:
                self.event('Alice', 'PLAY', card, from_zone=zone, cause=cause, repeat=True)
            for turn in range(1, turns + 1):
                for card, quantity in stayed.items():
                    self.event('Alice', 'STAY_IN_PLAY', card, quantity=quantity, turn=turn)
            for card in gone:
                self.event('Alice', 'TRASH', card, active_player='Bob', from_zone='IN_PLAY', turn=turns)
            self.event('Alice', 'GAIN', 'Silver', active_player='Bob', turn=turns)
            self.event('Alice', 'PLAY', 'Copper', turn=turns + 1)
            line = next((l for l in call('get_turn_log', 'G-1', turns + 1).split('\n') if 'Still in play' in l), ': ')
            return line.split(': ')[1]
        throne, court = 'Throne Room', "King's Court"
        doubled = lambda card, by=throne: [(card, 'HAND', by), (card, 'IN_PLAY', by)]
        shrine = [(throne, 'HAND', None), *doubled('Secluded Shrine')]
        wharf = [(throne, 'HAND', None), *doubled('Wharf')]
        self.assertEqual(left(*shrine, stayed={'Secluded Shrine': 1, throne: 1}), '')
        self.assertEqual(left(*shrine, stayed={'Secluded Shrine': 1, throne: 1}, turns=3), '')
        self.assertEqual(left(*shrine, *wharf, stayed={'Secluded Shrine': 1, throne: 2, 'Wharf': 1}), '1x Throne Room, 1x Wharf')
        # Only the Wharf was doubled.
        self.assertEqual(left(('Secluded Shrine', 'HAND', None), *wharf, stayed={'Secluded Shrine': 1, throne: 1, 'Wharf': 1}),
                         '1x Throne Room, 1x Wharf')
        # Without a recorded cause it is not clear what the Throne Room played; without zones it still is.
        self.assertEqual(left(('Secluded Shrine', None, None), stayed={'Secluded Shrine': 1, throne: 1}), '1x Throne Room')
        self.assertEqual(left(*[('Secluded Shrine', None, throne)] * 2, *wharf, stayed={'Secluded Shrine': 1, throne: 2, 'Wharf': 1}),
                         '1x Throne Room, 1x Wharf')
        # A King's Court on a Throne Room, and a Throne Room on a Throne Room.
        for outer, kept in ((court, {court: 1, throne: 1}), (throne, {throne: 2})):
            self.assertEqual(left((outer, 'HAND', None), (throne, 'HAND', outer), *doubled('Secluded Shrine'), (throne, 'IN_PLAY', outer),
                                  stayed={'Secluded Shrine': 1, **kept}), '')
        self.assertEqual(left((throne, 'HAND', None), *doubled('Search'), stayed={'Search': 1, throne: 1}, gone=['Search']), '')
        self.assertEqual(left(("King's Cache", 'HAND', None), *doubled('Cage', "King's Cache"),
                              stayed={'Cage': 1, "King's Cache": 1}, gone=['Cage']), '')
        # One Flagship repeated the Shrine; the other is still waiting.
        self.assertEqual(left(('Flagship', 'HAND', None), ('Secluded Shrine', 'HAND', None), ('Secluded Shrine', 'IN_PLAY', 'Flagship'),
                              ('Flagship', 'HAND', None), stayed={'Secluded Shrine': 1, 'Flagship': 2}), '1x Flagship')

    def test_kings_cache_triples(self):
        self.add_cards("King's Cache")
        self.event('Alice', 'PLAY', 'Gold', cause="King's Cache", quantity=3)
        self.assertIn("King's Cache tripled 1 card: Gold 1x in 1 game", call('get_repeated_cards', 'Alice'))

    def test_card_effects(self):
        self.assertIn('No events with a recorded cause', call('get_card_effects', 'Alice'))
        self.event('Bob', 'GAIN', 'Curse', active_player='Alice', from_zone='SUPPLY', cause='Witch')
        self.event('Bob', 'GAIN', 'Curse', turn=2, active_player='Alice', cause='Witch')
        self.event('Alice', 'DRAW', 'Copper', quantity=2, cause='Witch')
        self.event('Bob', 'GAIN', 'Curse', turn=3, active_player='Alice')
        self.event('Alice', 'DRAW', 'Copper', quantity=3, cause='Smithy')
        result = call('get_card_effects', 'Alice', 'Witch')
        self.assertIn('Witch:\n  - self: DRAW 2x Copper in 1 game\n  - opponents: GAIN 2x Curse in 1 game', result)
        self.assertNotIn('Smithy', result)
        self.assertIn('Smithy:', call('get_card_effects', 'Alice'))
        self.assertIn('No events', call('get_card_effects', 'Bob'))

    def test_victory_tokens_count_for_the_card_that_gave_them(self):
        self.add_cards('Monument', 'Bishop')
        for zone, quantity in (('HAND', 1), ('IN_PLAY', 2)):
            self.event('Alice', 'PLAY', 'Monument', quantity=quantity, from_zone=zone, cause="King's Court")
        self.event('Alice', 'VP_TOKEN', 'Monument', quantity=3)  # the card is the source, so no cause is needed
        self.event('Alice', 'VP_TOKEN', 'Monument', turn=2, cause='Monument')
        self.event('Bob', 'VP_TOKEN', 'Bishop', quantity=2)
        self.event('Alice', 'TRASH', 'Estate', active_player='Bob', cause='Bishop')
        monument = ['Monument:', '  - self: VP_TOKEN 4x Monument in 1 game']
        self.assertEqual(call('get_card_effects', 'Alice', 'Monument').split('\n')[1:-1], monument)
        self.assertEqual(call('get_card_effects', 'Alice').split('\n')[1:-1],
                         ["King's Court:", '  - self: PLAY 3x Monument in 1 game', *monument])
        self.assertEqual(call('get_card_effects', 'Bob').split('\n')[1:-1], [
            'Bishop:', '  - self: VP_TOKEN 2x Bishop in 1 game', '  - opponents: TRASH 1x Estate in 1 game'])

    def add_cards(self, *names, rules_text=None, victory=False):
        start = self.run_sql('SELECT COUNT(*) FROM cards')[0][0]
        for number, name in enumerate(names, start=start):
            self.run_sql("INSERT INTO cards (card_id, name, expansion, rules_text, is_victory) VALUES (%s, %s, 'Test', %s, %s)",
                         (f'X{number}', name, rules_text, victory))

    def kingdom(self):
        return {row[0] for row in self.run_sql("SELECT c.name FROM gamekingdomcards k JOIN cards c USING (card_id) WHERE game_id = 'G-1'")}

    def test_kingdom_size_warns_but_saves(self):
        self.add_cards(*(f'Card {n}' for n in range(10)))
        self.add_cards('Looting', rules_text='Event')
        self.add_cards('Cheap', rules_text='Trait')
        self.add_cards('Sword', rules_text='Loot')
        ten = [f'Card {n}' for n in range(10)]
        result = call('set_kingdom_cards', 'G-1', [*ten, 'Looting', 'Cheap'], replace=True)
        self.assertIn('Successfully logged 12', result)
        self.assertNotIn('WARNING', result)
        self.assertIn('now has 11 Kingdom cards', call('set_kingdom_cards', 'G-1', ['Smithy']))
        self.assertIn('Smithy', self.kingdom())
        for cards, message in ((['Witch', 'Copper', 'Sword'], 'Not Kingdom cards: Copper, Sword'),
                               (['Witch', 'Witches'], 'Listed twice or already recorded: Witch'),
                               (['Smithy'], 'already recorded: Smithy'), (['Colony'], 'set_platinum_colony')):
            self.assertIn(message, call('set_kingdom_cards', 'G-1', cards))
        self.assertIn('now has 9', call('set_kingdom_cards', 'G-1', ten[:9], replace=True))
        self.assertEqual(self.kingdom(), set(ten[:9]))
        self.assertIn('Error', call('set_kingdom_cards', 'G-1', ['Copper'], replace=True))
        self.assertEqual(self.kingdom(), set(ten[:9]))

    def test_scores_are_checked_against_decks_and_tokens(self):
        decks = {'Alice': {'Copper': 7, 'Estate': 3}, 'Bob': {'Colony': 2, 'Curse': 1}}
        self.event('Alice', 'VP_TOKEN', 'Smithy', quantity=4)
        self.assertNotIn('WARNING', self.finish((7, 19), (2, 1), 'Bob', final_decks=decks))
        result = self.finish((3, 19), (2, 1), 'Bob')
        self.assertIn('P001: reported 3 VP, but the saved final deck gives 3 and recorded victory tokens add 4, for 7', result)
        self.assertNotIn('P002', result.split('WARNING')[1])
        self.assertEqual(self.run_sql("SELECT score FROM gameplayers WHERE player_id = 'P001'"), [(3,)])

    def test_scores_without_saved_decks_and_unknown_victory_cards(self):
        self.add_cards('Mystery Hall', victory=True)
        self.event('Bob', 'BUY', 'Mystery Hall')
        result = self.finish((30, 20))
        self.assertIn('P001: reported 30 VP, but the deck calculated from the log gives 3', result)
        self.assertIn('P002: not checked, because the value of Mystery Hall is not known', result)

    def test_analytics(self):
        self.new_game('G-2')
        self.event('Alice', 'BUY', 'Witch', quantity=2)
        for game in ('G-1', 'G-2'):
            self.event('Alice', 'BUY', 'Gold', turn=2, quantity=6, game=game)
        self.assertIn('No Kingdom card buys', call('get_favorite_cards', 'Alice'))  # nothing finished yet
        self.finish(), self.finish((10, 20), (2, 1), 'Bob', game='G-2')
        self.assertIn('Witch: bought in 1 of 2 (50%) games, 2 copies', call('get_favorite_cards', 'Alice'))
        self.assertIn('Witch: won 1 of 1 (100%) when bought, 0 of 1 (0%) when available', call('get_card_win_rates', 'Alice'))
        self.assertIn('Big Money: 2 games, won 1 of 2', call('get_player_strategy', 'Alice'))
        self.new_game('G-3')  # unfinished, so not shared yet
        result = call('get_head_to_head', 'Alice', 'Bob')
        self.assertIn('over 2 shared finished game(s)', result)
        self.assertIn('P001 finished ahead: 1 of 2 (50%)', result)
        self.assertIn('Average score: P001 20.0 VP, P002 20.0 VP', result)

    def test_existing_games_are_not_tests(self):
        self.run_sql('ALTER TABLE games DROP COLUMN is_test')
        self.run_sql("UPDATE games SET notes = 'Test game, simulated'")
        self.run_sql(next(m for m in MIGRATIONS if m.name.startswith('009')).read_text())
        self.assertEqual(self.run_sql('SELECT game_id, is_test FROM games'), [('G-1', False)])

    def test_test_games_can_be_started_marked_and_unmarked(self):
        def tests():
            return [row[0] for row in self.run_sql('SELECT game_id FROM games WHERE is_test ORDER BY game_id')]
        self.assertIn('started game G-2', call('start_smart_game', ['Alice', 'Bob'], False))
        self.assertIn('This is a test game', call('start_smart_game', ['Alice', 'Bob'], False, test_game=True))
        self.assertEqual(tests(), ['G-3'])
        self.assertIn('Not found: G-9', call('set_test_game', ['G-1', 'G-9', 'G-2'], True))
        self.assertIn('Not found: G-9', call('set_test_game', ['G-3', 'G-9'], False))
        self.assertEqual(tests(), ['G-3'])
        self.assertEqual(call('set_test_game', ['G-1', 'G-2', 'G-3'], True),
                         'Marked 2 game(s) as test games: G-1, G-2.\nAlready test games: G-3.')
        self.assertEqual(tests(), ['G-1', 'G-2', 'G-3'])
        self.assertIn('Marked 2', call('set_test_game', ['G-1', 'G-3'], False))
        self.assertEqual(tests(), ['G-2'])
        self.assertIn('This is a test game', call('get_game_notes', 'G-2'))
        self.assertNotIn('test game', call('get_game_notes', 'G-1'))

    def test_statistics_leave_out_test_games(self):
        self.new_game('G-2')
        self.new_game('G-3')  # a test game with nothing recorded is not one a report left out
        for game in ('G-1', 'G-2'):
            self.event('Alice', 'BUY', 'Witch', game=game)
            self.event('Alice', 'BUY', 'Gold', quantity=5, game=game)
            self.event('Bob', 'GAIN', 'Curse', active_player='Alice', cause='Witch', game=game)
            self.event('Alice', 'PLAY', 'Smithy', cause='Throne Room', quantity=2, game=game)
        self.finish(), self.finish((10, 20), (2, 1), 'Bob', game='G-2')
        self.assertIn('Marked 2', call('set_test_game', ['G-2', 'G-3'], True))
        reports = (  # tool, arguments, text without the test game, text with it
            ('get_player_stats', ('Alice',), '- Games Played: 1\n- Wins: 1 (100.0% Win Rate)\n- Avg Score: 30.0 VP',
             '- Games Played: 2\n- Wins: 1 (50.0% Win Rate)\n- Avg Score: 20.0 VP'),
            ('get_favorite_cards', ('Alice',), 'Witch: bought in 1 of 1', 'Witch: bought in 2 of 2'),
            ('get_card_win_rates', (), 'Witch: won 1 of 1', 'Witch: won 1 of 2'),
            ('get_head_to_head', ('Alice', 'Bob'), 'over 1 shared', 'over 2 shared'),
            ('get_player_strategy', ('Alice',), 'over 1 finished', 'over 2 finished'),
            ('get_card_effects', ('Alice',), 'GAIN 1x Curse in 1 game', 'GAIN 2x Curse in 2 games'),
            ('get_repeated_cards', (), 'Smithy 1x in 1 game', 'Smithy 2x in 2 games'))
        for tool, args, without, included in reports:
            with self.subTest(tool=tool):
                result = call(tool, *args)
                self.assertIn(without, result)
                self.assertTrue(result.endswith('\nTest games left out: 1.'), result)
                result = call(tool, *args, include_test_games=True)
                self.assertIn(included, result)
                self.assertTrue(result.endswith('\nTest games included: 1.'), result)
        call('set_test_game', ['G-1'], True)
        for tool, args, *_ in reports:  # still said when only test games are left
            with self.subTest(tool=tool):
                result = call(tool, *args)
                self.assertTrue(result.startswith('No '), result)
                self.assertTrue(result.endswith('\nTest games left out: 2.'), result)
        self.assertIn('BUY: 1x Witch', call('get_turn_log', 'G-2', 1))
        self.assertIn('Successfully', self.event('Bob', 'BUY', 'Silver', game='G-3'))

    def test_repeated_cards(self):
        self.add_cards('Tiara', 'Flagship', 'Vassal')
        def play(card, cause, times, player='Alice', turn=1, first='HAND'):
            self.assertIn('Successfully', self.event(player, 'PLAY', card, turn=turn, cause=cause, from_zone=first))
            if times > 1:
                self.assertIn('Successfully', self.event(player, 'PLAY', card, turn=turn, cause=cause,
                                                         from_zone='IN_PLAY', quantity=times - 1))
        self.assertIn('No doubled or tripled cards recorded for any player', call('get_repeated_cards'))
        play("King's Court", "King's Court", 3)
        play('Smithy', "King's Court", 3)
        play('Witch', "King's Court", 3)
        play('Smithy', "King's Court", 3, turn=2)
        play('Gold', 'Tiara', 2, turn=2)
        play('Smithy', 'Throne Room', 2, player='Bob')
        play('Smithy', 'Flagship', 1, player='Bob', turn=2)  # the normal first play, not a repeat
        play('Smithy', 'Flagship', 1, player='Bob', turn=2, first='IN_PLAY')
        play('Smithy', 'Vassal', 1, player='Bob', turn=2, first='DISCARD')
        self.event('Bob', 'PLAY', 'Smithy', turn=3)
        alice = call('get_repeated_cards', 'Alice')
        self.assertIn("  - King's Court tripled 4 cards: Smithy 2x in 1 game, King's Court 1x in 1 game, Witch 1x in 1 game", alice)
        self.assertIn('  - Tiara doubled 1 card: Gold 1x in 1 game', alice)
        self.assertNotIn('Bob', alice)
        everyone = call('get_repeated_cards')
        self.assertIn('Alice (P001):', everyone)
        self.assertIn('Bob (P002):\n  - Flagship doubled 1 card: Smithy 1x in 1 game\n'
                      '  - Throne Room doubled 1 card: Smithy 1x in 1 game', everyone)
        self.assertNotIn('Vassal', everyone)

    def test_repeated_cards_without_zones(self):
        self.event('Alice', 'PLAY', 'Smithy', cause="King's Court", quantity=3)
        self.event('Alice', 'PLAY', 'Witch', cause='Throne Room', quantity=4)
        result = call('get_repeated_cards', 'Alice')
        self.assertIn("King's Court tripled 1 card: Smithy 1x", result)
        self.assertIn('Throne Room doubled 2 cards: Witch 2x', result)

    def test_strategy_counts_only_the_players_own_choices(self):
        self.add_cards('Swindler', 'Corsair', 'Watchtower', 'Bishop')
        self.event('Alice', 'BUY', 'Witch')
        self.event('Alice', 'TRASH', 'Estate', cause='Smithy')
        self.event('Alice', 'TRASH', 'Gold', cause='Corsair')  # an opponent's Corsair, on her own turn
        self.event('Alice', 'TRASH', 'Copper', active_player='Bob', cause='Swindler')
        self.event('Alice', 'GAIN', 'Smithy', quantity=5, active_player='Bob', cause='Swindler')
        self.event('Alice', 'TRASH', 'Curse', active_player='Bob', cause='Watchtower')
        self.event('Alice', 'TRASH', 'Copper', active_player='Bob', cause='Bishop')
        self.finish()
        result = call('get_player_strategy', 'Alice')
        self.assertIn('Added 1 Actions (0 Attacks) and 0 Treasures; trashed 3. Actions: 1 Witch', result)

    def rising_sun_kingdom(self, *extra, **kwargs):
        """Eight plain cards, two Omens, and the given Prophecies and other cards."""
        self.add_cards(*(f'Card {n}' for n in range(8)), 'Poet', 'Kitsune', 'Riverboat', 'Ninja', 'Market')
        self.add_cards('Kind Emperor', 'Bureaucracy', 'Divine Wind', 'Approaching Army', rules_text='Prophecy')
        self.add_cards('Practice', rules_text='Event')
        self.run_sql("UPDATE cards SET is_attack = TRUE WHERE name IN ('Kitsune', 'Ninja')")
        return call('set_kingdom_cards', 'G-1', [*(f'Card {n}' for n in range(8)), 'Poet', 'Kitsune', *extra],
                    replace=True, **kwargs)

    def test_omens_count_down_to_the_prophecy(self):
        result = self.rising_sun_kingdom('Kind Emperor')
        self.assertNotIn('WARNING', result)
        self.assertIn('Kind Emperor starts with 5 Sun tokens', result)
        self.assertIn('has 4 Sun tokens left', self.event('Alice', 'PLAY', 'Poet'))
        self.assertNotIn('Sun token', self.event('Alice', 'BUY', 'Kitsune'))
        self.assertNotIn('Sun token', self.event('Alice', 'PLAY', 'Smithy'))
        batch = [oracle.RecordedEvent(action_type='PLAY', card_identifier='Kitsune', quantity=1, cause='Throne Room',
                                      from_zone=zone) for zone in ('HAND', 'IN_PLAY')]
        self.assertIn('has 2 Sun tokens left', call('log_ordered_events', 'G-1', 'Bob', 1, batch))
        self.assertIn('Not active yet: 2 of 5 Sun tokens left.\nSun tokens removed: Alice (P001) 1, Bob (P002) 2.',
                      call('get_prophecy_status', 'G-1'))
        last = call('log_complete_turn', 'G-1', 'Alice', 2, {'Poet': 3, 'Copper': 2}, {'Poet': 3, 'Copper': 0}, {})
        self.assertIn('Kind Emperor is now active', last)
        self.assertIn('GAIN to HAND', last)
        self.assertNotIn('Sun token', self.event('Bob', 'PLAY', 'Poet', turn=2))
        status = call('get_prophecy_status', 'G-1')
        self.assertIn('Active: Alice (P001) removed the last Sun token with Poet on Turn 2', status)
        self.assertIn('Sun tokens removed: Alice (P001) 3, Bob (P002) 2.', status)

    def test_trait_piles(self):
        self.add_cards('Cheap', 'Reckless', rules_text='Trait')
        self.assertIn('which pile Cheap is on is not recorded', call('set_kingdom_cards', 'G-1', ['Cheap']))
        self.assertIn('Cheap is on a pile that was not recorded', call('get_game_notes', 'G-1'))
        result = call('set_kingdom_cards', 'G-1', [], trait_piles={'Cheap': 'Smithy', 'Reckless': 'Witches'})
        self.assertIn('logged 1 kingdom cards for G-1. Cheap is on Smithy. Reckless is on Witch.', result)
        self.assertNotIn('NOTE', result)
        self.assertIn('Cheap is on Witch', call('set_kingdom_cards', 'G-1', [], trait_piles={'Cheap': 'Witch'}))
        for piles in ({'Smithy': 'Cheap'}, {'Smithy': 'Witch'}, {'Cheap': 'Lurker'}, {'Cheap': 'Reckless'}):
            self.assertIn('Error', call('set_kingdom_cards', 'G-1', [], trait_piles=piles))
        self.assertIn('Cheap is on Witch.\nReckless is on Witch.', call('get_game_notes', 'G-1'))
        # A corrected list has to say again where the Traits are.
        self.assertIn('which pile Cheap is on', call('set_kingdom_cards', 'G-1', ['Lurker', 'Cheap'], replace=True))
        self.assertIn('Cheap is on Lurker', call('set_kingdom_cards', 'G-1', ['Lurker', 'Cheap'], replace=True,
                                                 trait_piles={'Cheap': 'Lurker'}))

    def test_reckless_omens_remove_two_sun_tokens(self):
        self.add_cards('Reckless', rules_text='Trait')
        self.rising_sun_kingdom('Kind Emperor', 'Reckless')
        self.assertIn('has 4 Sun tokens left', self.event('Alice', 'PLAY', 'Poet'))
        self.assertIn('this count is too low', call('get_prophecy_status', 'G-1'))
        # Recording the pile later corrects the plays already recorded.
        call('set_kingdom_cards', 'G-1', [], trait_piles={'Reckless': 'Poet'})
        status = call('get_prophecy_status', 'G-1')
        self.assertIn('3 of 5 Sun tokens left', status)
        self.assertIn('each play of it removes two', status)
        self.assertIn('has 2 Sun tokens left', self.event('Bob', 'PLAY', 'Kitsune'))
        self.assertNotIn('active', self.event('Bob', 'PLAY', 'Kitsune', turn=2))
        self.assertIn('Kind Emperor is now active', self.event('Alice', 'PLAY', 'Poet', turn=2))
        self.assertNotIn('Sun token', self.event('Bob', 'PLAY', 'Poet', turn=3))
        self.assertIn('Sun tokens removed: Alice (P001) 3, Bob (P002) 2.', call('get_prophecy_status', 'G-1'))

    def test_reckless_omen_brings_divine_wind_early(self):
        self.add_cards('Reckless', rules_text='Trait')
        self.divine_wind_game(6, omens=3)
        self.assertIn('New 1', self.available('P001'))  # 3 of 5 tokens: the switch is unknown, so every pile counts
        self.assertIn('Reckless is on Poet', call('set_kingdom_cards', 'G-1', [], trait_piles={'Reckless': 'Poet'}))
        self.assertNotIn('New 1', self.available('P001'))
        self.assertIn('New 1', self.available('P002'))

    def test_omen_without_a_prophecy(self):
        self.assertIn('Kitsune, Poet needs a Prophecy', self.rising_sun_kingdom())
        self.assertIn('does not have exactly one Prophecy', self.event('Alice', 'PLAY', 'Poet'))
        self.assertIn('no Prophecy recorded and 1 Omen plays', call('get_prophecy_status', 'G-1'))
        self.assertIn('not found', call('get_prophecy_status', 'G-9'))
        self.assertIn('a game has one Prophecy', call('set_kingdom_cards', 'G-1', ['Kind Emperor', 'Bureaucracy']))

    def test_approaching_army_adds_an_attack_pile(self):
        self.assertIn('it should have 11', self.rising_sun_kingdom('Approaching Army'))
        self.assertNotIn('WARNING', call('set_kingdom_cards', 'G-1', ['Ninja']))
        self.run_sql('UPDATE cards SET is_attack = FALSE')
        self.assertIn('no Attack is recorded', call('set_kingdom_cards', 'G-1', ['Practice']))

    def test_riverboat_card_is_set_aside(self):
        self.rising_sun_kingdom('Kind Emperor')
        eight = [f'Card {n}' for n in range(8)]
        kingdom = [*eight, 'Riverboat', 'Poet', 'Kind Emperor']
        self.assertIn('set aside for Riverboat is not recorded', call('set_kingdom_cards', 'G-1', kingdom, replace=True))
        self.assertNotIn('WARNING', call('set_kingdom_cards', 'G-1', [], riverboat_card='Market'))
        self.assertIn('already recorded: Poet', call('set_kingdom_cards', 'G-1', [], riverboat_card='Poet'))
        no_omen = [*eight, 'Riverboat', 'Ninja', 'Kind Emperor']
        self.assertIn('no Omen', call('set_kingdom_cards', 'G-1', no_omen, replace=True, riverboat_card='Market'))
        self.assertNotIn('WARNING', call('set_kingdom_cards', 'G-1', no_omen, replace=True, riverboat_card='Kitsune'))
        call('set_kingdom_cards', 'G-1', kingdom, replace=True, riverboat_card='Market')
        for card in ('Gold', 'Practice'):
            self.assertIn('Error', call('set_kingdom_cards', 'G-1', [], riverboat_card=card))
        self.assertIn('No cards supplied', call('set_kingdom_cards', 'G-1', []))
        self.assertIn('Successfully', self.event('Alice', 'PLAY', 'Market', cause='Riverboat', from_zone='SET_ASIDE'))
        self.event('Alice', 'BUY', 'Riverboat')
        self.finish()
        rates = call('get_card_win_rates')
        self.assertIn('Riverboat: won 1 of 1', rates)
        self.assertNotIn('Market', rates)
        self.assertNotIn('Market', call('finish_game', 'G-1', 'Alice', {'Alice': 30, 'Bob': 20}, {'Alice': 1, 'Bob': 2}))

    def test_divine_wind_replaces_the_kingdom(self):
        self.add_cards(*(f'New {n}' for n in range(11)))
        new = [f'New {n}' for n in range(10)]
        self.rising_sun_kingdom('Kind Emperor')
        self.assertIn('not the Prophecy recorded', call('set_kingdom_cards', 'G-1', new, divine_wind=True))
        self.assertNotIn('WARNING', call('set_kingdom_cards', 'G-1', [
            *(f'Card {n}' for n in range(8)), 'Poet', 'Kitsune', 'Divine Wind'], replace=True))
        self.assertIn('9 Divine Wind piles are recorded instead of 10',
                      call('set_kingdom_cards', 'G-1', new[:9], divine_wind=True))
        self.assertNotIn('WARNING', call('set_kingdom_cards', 'G-1', [*new[:9], 'New 10'], replace=True, divine_wind=True))
        self.assertEqual(self.run_sql('SELECT role, COUNT(*) FROM gamekingdomcards GROUP BY role ORDER BY role'),
                         [('DIVINE_WIND', 10), (None, 11)])

    def test_divine_wind_stops_asking_for_recorded_piles(self):
        new = [f'New {n}' for n in range(10)]
        self.add_cards(*new)
        self.rising_sun_kingdom('Divine Wind')
        self.assertIn('Ask for the ten new ones', self.event('Alice', 'PLAY', 'Poet', quantity=5))
        self.assertIn('Ask for the ten new ones', call('get_prophecy_status', 'G-1'))
        call('set_kingdom_cards', 'G-1', new[:4], divine_wind=True)
        self.assertIn('4 of the ten new ones are recorded. Ask for the rest', call('get_prophecy_status', 'G-1'))
        call('set_kingdom_cards', 'G-1', new[4:], divine_wind=True)
        status = call('get_prophecy_status', 'G-1')
        self.assertIn('ten new ones are already recorded', status)
        self.assertNotIn('Ask for', status)

    def divine_wind_game(self, switch_turn, omens=5):
        """Ten turns each. Bob, who plays second, removes the last Sun token on switch_turn."""
        self.add_cards(*(f'New {n}' for n in range(10)))
        self.rising_sun_kingdom('Divine Wind', 'Practice')
        self.event('Alice', 'BUY', 'Card 0')
        self.event('Bob', 'BUY', 'Card 0')
        self.event('Bob', 'PLAY', 'Poet', turn=switch_turn, quantity=omens)
        self.assertNotIn('WARNING', call('set_kingdom_cards', 'G-1', [f'New {n}' for n in range(10)], divine_wind=True))
        for player in ('Alice', 'Bob'):
            self.event(player, 'BUY', 'New 0', turn=10)
            self.event(player, 'BUY', 'Practice', turn=10)
        self.finish()

    def available(self, player):
        with oracle.get_db_connection() as conn, conn.cursor() as cur:
            return {row['name']: row['available'] for row in oracle.kingdom_card_history(cur, player, False, False)[0]}

    def test_divine_wind_piles_out_briefly_are_left_out(self):
        # Alice had the new piles on turns 7 to 10, and Bob on turns 6 to 10.
        self.divine_wind_game(6)
        alice, bob = self.available('P001'), self.available('P002')
        self.assertIn('Card 1', alice)
        self.assertIn('Card 1', bob)  # turns 1 to 5
        self.assertNotIn('New 0', alice)  # even though she bought it
        self.assertNotIn('New 1', alice)
        self.assertEqual((bob['New 0'], bob['New 1']), (1, 1))
        self.assertEqual(alice['Practice (Event)'], 1)
        self.assertNotIn('New 0', call('get_favorite_cards', 'Alice'))
        self.assertIn('New 0: bought in 1 of 1', call('get_favorite_cards', 'Bob'))

    def test_divine_wind_replacing_the_first_piles_early(self):
        self.divine_wind_game(5)
        self.assertIn('Card 0', self.available('P001'))  # turns 1 to 5
        bob = self.available('P002')
        self.assertNotIn('Card 0', bob)  # turns 1 to 4
        self.assertIn('New 1', bob)
        self.assertEqual(bob['Practice (Event)'], 1)

    def test_divine_wind_without_enough_recorded_omens_counts_every_pile(self):
        self.divine_wind_game(9, omens=4)
        for player in ('P001', 'P002'):
            self.assertLessEqual({'Card 1', 'New 0', 'New 1', 'Practice (Event)'}, set(self.available(player)))

    def test_events_and_prophecies_in_reports(self):
        self.rising_sun_kingdom('Bureaucracy', 'Practice')
        self.event('Alice', 'BUY', 'Practice')
        self.event('Alice', 'PLAY', 'Smithy', cause='Practice', quantity=2)
        self.event('Bob', 'GAIN', 'Silver', active_player='Alice', cause='Witch')
        self.event('Bob', 'GAIN', 'Copper', active_player='Alice', cause='Bureaucracy')
        alice = call('get_card_effects', 'Alice')
        self.assertIn('Practice (Event):\n  - self: PLAY 2x Smithy', alice)
        self.assertNotIn('Bureaucracy', alice)
        self.assertIn('Bureaucracy (Prophecy):\n  - self: GAIN 1x Copper', call('get_card_effects', 'Bob'))
        self.finish()
        self.assertIn('Practice (Event): bought in 1 of 1', call('get_favorite_cards', 'Alice'))

    def test_shadow_cards_played_from_the_deck(self):
        self.rising_sun_kingdom('Kind Emperor')
        for zone in ('DECK', 'IN_PLAY'):
            self.assertIn('Successfully', self.event('Alice', 'PLAY', 'Ninja', cause='Throne Room', from_zone=zone))
        self.assertIn('Throne Room doubled 1 card: Ninja 1x', call('get_repeated_cards', 'Alice'))
        self.assertIn('PLAY: 1x Ninja (from deck, because of Throne Room)', call('get_turn_log', 'G-1', 1))

    def test_every_prophecy_has_recording_advice(self):
        self.assertEqual(len(oracle.PROPHECY_RECORDING), 15)

    def ten_piles(self, *cards, **landscapes):
        """Records these Kingdom cards, filled up to ten, plus Events, Traits and so on by name."""
        known = {row[0] for row in self.run_sql('SELECT name FROM cards')}
        self.add_cards(*(card for card in cards if card not in known), *(f'Filler {n}' for n in range(10 - len(cards))))
        for name, kind in landscapes.items():
            if name not in known:
                self.add_cards(name, rules_text=kind)
        self.assertIn('Successfully', call('set_kingdom_cards', 'G-1', [
            *cards, *(f'Filler {n}' for n in range(10 - len(cards))), *landscapes], replace=True))

    def turn(self, player, number, *events, **kwargs):
        """Records (action, card, quantity, from_zone, cause, to_zone, cause_player, token) events; all but the first two are optional."""
        fields = ('action_type', 'card_identifier', 'quantity', 'from_zone', 'cause', 'to_zone', 'cause_player', 'token')
        batch = [oracle.RecordedEvent(**{'quantity': 1, **dict(zip(fields, event))}) for event in events]
        self.assertIn('Recorded', call('log_ordered_events', 'G-1', player, number, batch, **kwargs))

    def assert_no_findings(self):
        before = self.run_sql('SELECT * FROM gameevents ORDER BY event_id')
        result = call('check_game', 'G-1')
        self.assertIn('Nothing wrong was found', result)
        for heading in (oracle.LIKELY, oracle.WORTH_CHECKING, oracle.UNCLEAR):
            self.assertNotIn(heading, result)
        self.assertEqual(self.run_sql('SELECT * FROM gameevents ORDER BY event_id'), before)

    def test_adventures_cards_are_registered(self):
        count = lambda where: self.run_sql(f"SELECT COUNT(*) FROM cards WHERE expansion = 'Adventures' AND {where}")[0][0]
        self.assertEqual([count(f"rules_text = '{kind}'") for kind in ('Kingdom Card', 'Event', 'Traveller')], [30, 20, 8])
        named = {row[0] for row in self.run_sql("SELECT name FROM cards WHERE expansion = 'Adventures'")}
        for names in (oracle.RESERVE_CARDS, oracle.TOKEN_GIVERS, oracle.JOURNEY_CARDS, ('Haunted Woods', 'Swamp Hag', 'Mission')):
            self.assertLessEqual(set(names), named)

    def reserve(self, card):
        """Plays a Reserve card from hand, which puts it on the Tavern mat."""
        return ('PLAY', card, 1, 'HAND'), ('SET_ASIDE', card, 1, 'IN_PLAY', card)

    def test_reserve_cards_are_called_from_the_tavern_mat(self):
        self.ten_piles('Guide', 'Distant Lands', 'Miser', 'Wine Merchant')
        self.turn('Alice', 1, ('BUY', 'Guide'), ('BUY', 'Distant Lands', 2), ('BUY', 'Miser'), ('BUY', 'Wine Merchant'))
        self.turn('Bob', 1, ('PLAY', 'Copper'))
        self.turn('Alice', 2, *self.reserve('Guide'), ('DRAW', 'Distant Lands', 1, 'DECK', 'Guide'), *self.reserve('Distant Lands'),
                  ('PLAY', 'Miser'), ('SET_ASIDE', 'Copper', 1, 'HAND', 'Miser'), *self.reserve('Wine Merchant'),
                  ('DISCARD', 'Wine Merchant', 1, 'SET_ASIDE', 'Wine Merchant'))
        self.turn('Bob', 2, ('PLAY', 'Copper'))
        self.assertIn('Alice (P001): Tavern mat: 1x Copper, 1x Distant Lands, 1x Guide.', call('get_mats_and_tokens', 'G-1'))
        self.turn('Alice', 3, ('CALL', 'Guide'), ('DISCARD', 'Copper', 5, 'HAND', 'Guide'), ('DRAW', 'Estate', 5, 'DECK', 'Guide'))
        self.turn('Bob', 3, ('PLAY', 'Copper'))
        result = call('get_mats_and_tokens', 'G-1')
        self.assertIn('Alice (P001): Tavern mat: 1x Copper, 1x Distant Lands. Tokens: none on piles.', result)
        self.assertIn('Bob (P002): Tavern mat: empty.', result)
        self.assert_no_findings()
        # Only the Distant Lands on the mat is worth 4.
        self.assertNotIn('WARNING', self.finish((7, 3)))
        self.assertIn('Distant Lands recorded on the Tavern mat adds 4', self.finish((11, 3)))
        # Called again, although it never went back to the mat.
        self.assertIn('NOTE: more Guide called', self.event('Alice', 'CALL', 'Guide', 4, correction=True))
        self.assertIn('1 more Guide called than recorded', call('check_game', 'G-1'))

    def test_exchange_is_not_a_gain(self):
        self.ten_piles('Page')
        self.turn('Alice', 1, ('BUY', 'Page'))
        self.turn('Bob', 1, ('PLAY', 'Copper'))
        batch = [oracle.RecordedEvent(action_type='EXCHANGE', card_identifier='Treasure Hunter', quantity=1)]
        self.assertIn('two events in one', call('log_ordered_events', 'G-1', 'Alice', 2, batch))
        self.assertIn('two events in one', self.event('Alice', 'EXCHANGE', 'Treasure Hunter', 2))
        self.assertIn('Not Kingdom cards: Warrior', call('set_kingdom_cards', 'G-1', ['Warrior']))
        self.turn('Alice', 2, ('PLAY', 'Page', 1, 'HAND'), ('RETURN', 'Page', 1, 'IN_PLAY', 'Page'),
                  ('EXCHANGE', 'Treasure Hunter', 1, 'NON_SUPPLY', 'Page'))
        self.turn('Bob', 2, ('PLAY', 'Copper'))
        self.turn('Alice', 3, ('PLAY', 'Treasure Hunter', 1, 'HAND'))
        self.turn('Bob', 3, ('PLAY', 'Copper'))
        self.assert_no_findings()
        result = self.finish((3, 3), (1, 1), None, turns_taken={'Alice': 3, 'Bob': 3})
        self.assertIn('1 Treasure Hunter', result)
        self.assertNotIn('Page', result)
        strategy = call('get_player_strategy', 'Alice')
        self.assertIn('Added 1 Actions', strategy)
        self.assertNotIn('Treasure Hunter', strategy)

    def test_tokens(self):
        self.ten_piles('Smithy', 'Relic', 'Ranger', Pathfinding='Event')
        self.turn('Alice', 1, ('BUY', 'Pathfinding'), ('TOKEN', 'Smithy', 1, None, 'Pathfinding'))
        self.turn('Alice', 2, ('PLAY', 'Ranger', 3))
        event = lambda card, cause, **more: call('log_game_event', 'G-1', 'Alice', 3, 'TOKEN', card, 1, cause=cause, **more)
        self.assertIn('Say which token', event('Smithy', 'Teacher'))
        self.assertIn('Unknown token', event('Smithy', 'Teacher', token='+2 Cards'))
        self.assertIn('must be the pile', event('Pathfinding', None))
        self.assertIn('only for the action type TOKEN', self.event('Alice', 'PLAY', 'Smithy', token='+1 Card'))
        self.turn('Alice', 3, ('TOKEN', 'Smithy', 1, None, 'Teacher', None, None, '+1 Action'), ('TOKEN', 'Ranger', 1, None, 'Teacher', None, None, '+1 Card token'))
        self.turn('Bob', 3, ('TOKEN', 'Relic', 1, None, 'Relic'), active_player='Alice')
        self.assertEqual(self.run_sql('SELECT token FROM gameevents WHERE token IS NOT NULL ORDER BY event_id'),
                         [('PLUS_CARD',), ('PLUS_ACTION',), ('PLUS_CARD',), ('MINUS_CARD',)])
        log = call('get_turn_log', 'G-1', 3)
        self.assertIn('TOKEN: +1 Action token on Smithy (because of Teacher)', log)
        self.assertIn('TOKEN: -1 Card token (because of Relic)', log)
        self.assertIn('Alice (P001): Tavern mat: empty. Tokens: +1 Card token on Ranger; +1 Action token on Smithy. '
                      'Journey token: face down.', call('get_mats_and_tokens', 'G-1'))
        self.assertIn('opponents: TOKEN 1x Relic', call('get_card_effects', 'Alice', 'Relic'))
        with self.assertRaises(psycopg2.Error):
            self.run_sql("UPDATE gameevents SET token = NULL")

    def add_third_player(self):
        self.run_sql("INSERT INTO players (player_id, first_name) VALUES ('P003', 'Cara')")
        self.run_sql("INSERT INTO gameplayers (game_id, player_id, seat_order) VALUES ('G-1', 'P003', 3)")

    def caras_owners(self):
        return [row[0] for row in self.run_sql("""SELECT cause_player_id FROM gameevents WHERE player_id = 'P003'
                                                  AND cause_card_id IS NOT NULL ORDER BY event_id""")]

    def test_swamp_hags_each_give_their_own_curse(self):
        self.add_third_player()
        for player in ('Alice', 'Bob'):
            self.turn(player, 1, ('PLAY', 'Swamp Hag'), ('STAY_IN_PLAY', 'Swamp Hag'))
        self.turn('Cara', 1, ('BUY', 'Silver'), ('GAIN', 'Curse', 2, 'SUPPLY', 'Swamp Hag'), ('BUY', 'Copper'),
                  ('GAIN', 'Curse', 2, 'SUPPLY', 'Swamp Hag'))
        self.assertEqual(self.caras_owners(), ['P001', 'P002', 'P001', 'P002'])
        self.assertIn('opponents: GAIN 2x Curse', call('get_card_effects', 'Alice', 'Swamp Hag'))
        self.assertIn("self, from Bob's copy: GAIN 2x Curse", call('get_card_effects', 'Cara', 'Swamp Hag'))

    def test_swamp_hag_with_too_few_curses_stays_open(self):
        self.add_third_player()
        for player in ('Alice', 'Bob'):
            self.turn(player, 1, ('PLAY', 'Swamp Hag'), ('STAY_IN_PLAY', 'Swamp Hag'))
        self.turn('Cara', 1, ('BUY', 'Silver'), ('GAIN', 'Curse', 1, 'SUPPLY', 'Swamp Hag'))
        self.assertEqual(self.caras_owners(), [None])
        self.assertIn("because of Alice's or Bob's Swamp Hag", call('get_turn_log', 'G-1', 1))

    def test_haunted_woods_is_shared_and_champion_protects(self):
        self.add_third_player()
        for player in ('Alice', 'Bob'):
            self.turn(player, 1, ('PLAY', 'Haunted Woods'), ('STAY_IN_PLAY', 'Haunted Woods'))
        self.turn('Cara', 1, ('BUY', 'Silver'), ('TOPDECK', 'Estate', 2, 'HAND', 'Haunted Woods'))
        self.assertIn("because of Alice's or Bob's Haunted Woods", call('get_turn_log', 'G-1', 1))
        self.turn('Alice', 2, ('PLAY', 'Champion'), ('STAY_IN_PLAY', 'Champion'))
        self.turn('Bob', 2, ('PLAY', 'Swamp Hag'), ('STAY_IN_PLAY', 'Swamp Hag'))
        self.turn('Cara', 2, ('PLAY', 'Swamp Hag'), ('STAY_IN_PLAY', 'Swamp Hag'), ('STAY_IN_PLAY', 'Hireling'))
        self.turn('Alice', 3, ('BUY', 'Silver'), ('GAIN', 'Curse', 1, 'SUPPLY', 'Swamp Hag'))
        # Alice's Champion was out before both Swamp Hags, so the log cannot say how she was hurt.
        self.assertEqual(self.run_sql("SELECT cause_player_id FROM gameevents WHERE player_id = 'P001' AND action_type = 'GAIN'"), [(None,)])

    def test_mission_gives_an_extra_turn(self):
        self.turn('Alice', 1, ('BUY', 'Mission'))
        self.turn('Bob', 1, ('BUY', 'Mission'))
        self.turn('Bob', 1, ('PLAY', 'Copper'), extra_turn=1)
        self.turn('Alice', 2, ('BUY', 'Silver'))
        self.assertIn('Nothing recorded for the extra turn (from Journey, Mission or Outpost) of Alice (P001):', call('get_turn_log', 'G-1', 1))

    def test_inherited_estates_and_royal_carriage(self):
        self.ten_piles('Caravan', 'Royal Carriage', 'Hireling', Inheritance='Event')
        self.turn('Alice', 1, ('BUY', 'Inheritance'), ('TOKEN', 'Caravan', 1, None, 'Inheritance'), ('BUY', 'Royal Carriage'),
                  ('BUY', 'Hireling'))
        self.turn('Bob', 1, ('PLAY', 'Copper'))
        self.turn('Alice', 2, *self.reserve('Royal Carriage'), ('PLAY', 'Estate', 1, 'HAND'),
                  ('PLAY', 'Caravan', 1, 'SET_ASIDE', 'Inheritance'), ('STAY_IN_PLAY', 'Estate'))
        self.turn('Bob', 2, ('PLAY', 'Copper'))
        self.turn('Alice', 3, ('PLAY', 'Hireling', 1, 'HAND'), ('CALL', 'Royal Carriage'),
                  ('PLAY', 'Hireling', 1, 'IN_PLAY', 'Royal Carriage'), ('STAY_IN_PLAY', 'Hireling'), ('STAY_IN_PLAY', 'Royal Carriage'))
        self.turn('Bob', 3, ('PLAY', 'Copper'))
        self.turn('Alice', 4, ('DRAW', 'Copper', 2, 'DECK', 'Hireling'), ('STAY_IN_PLAY', 'Hireling'), ('STAY_IN_PLAY', 'Royal Carriage'))
        self.turn('Bob', 4, ('PLAY', 'Copper'))
        self.turn('Alice', 5, ('DRAW', 'Copper', 2, 'DECK', 'Hireling'), ('STAY_IN_PLAY', 'Hireling'), ('STAY_IN_PLAY', 'Royal Carriage'))
        self.turn('Bob', 5, ('PLAY', 'Copper'))
        self.assertIn('Turn 3: 1x Estate', call('get_turn_log', 'G-1', 3))
        self.assertIn('Turn 5: 1x Hireling, 1x Royal Carriage', call('get_turn_log', 'G-1', 5))
        self.assertIn('Royal Carriage doubled 1 card: Hireling', call('get_repeated_cards', 'Alice'))
        result = call('check_game', 'G-1')
        for heading in (oracle.LIKELY, oracle.WORTH_CHECKING):
            self.assertNotIn(heading + ':', result)

    def test_check_game_accepts_durations(self):
        self.ten_piles('Wharf', 'Blockade', 'Secluded Shrine')
        self.turn('Alice', 1, ('BUY', 'Wharf'))
        self.turn('Bob', 1, ('BUY', 'Secluded Shrine'))
        self.turn('Alice', 2, ('PLAY', 'Wharf', 1, 'HAND'), ('DRAW', 'Copper', 2), ('BUY', 'Blockade'), ('STAY_IN_PLAY', 'Wharf'))
        self.turn('Bob', 2, ('PLAY', 'Secluded Shrine'), ('STAY_IN_PLAY', 'Secluded Shrine'))
        call('log_starting_hand', 'G-1', 'Alice', 3, {'Copper': 3, 'Estate': 1, 'Blockade': 1})
        self.turn('Alice', 3, ('DRAW', 'Copper', 2, 'DECK', 'Wharf'), ('PLAY', 'Blockade'),
                  ('GAIN', 'Silver', 1, 'SUPPLY', 'Blockade', 'SET_ASIDE'), ('STAY_IN_PLAY', 'Blockade'))
        self.turn('Bob', 3, ('BUY', 'Silver'), ('GAIN', 'Curse', 1, 'SUPPLY', 'Blockade'), ('TRASH', 'Copper', 2, 'HAND', 'Secluded Shrine'))
        self.turn('Alice', 4, ('DRAW', 'Silver', 1, 'SET_ASIDE', 'Blockade'), ('PLAY', 'Wharf'), ('STAY_IN_PLAY', 'Wharf'))
        self.turn('Bob', 4, ('PLAY', 'Secluded Shrine'), ('STAY_IN_PLAY', 'Secluded Shrine'))
        self.turn('Alice', 5, ('DRAW', 'Copper', 2, 'DECK', 'Wharf'), ('PLAY', 'Silver'))
        self.turn('Bob', 5, ('STAY_IN_PLAY', 'Secluded Shrine'))  # no Treasure gained yet
        self.turn('Alice', 6, ('BUY', 'Estate'))
        self.assert_no_findings()
        self.finish((4, 2), final_decks={'Alice': {'Copper': 7, 'Estate': 4, 'Silver': 1, 'Wharf': 1, 'Blockade': 1}})
        self.assert_no_findings()

    def test_check_game_accepts_masquerade(self):
        self.ten_piles('Masquerade')
        self.turn('Alice', 1, ('BUY', 'Masquerade'))
        self.turn('Bob', 1, ('BUY', 'Silver'))
        self.turn('Alice', 2, ('PLAY', 'Masquerade'), ('DRAW', 'Copper', 2))
        self.assertIn('Recorded', self.masquerade({'Alice': 'Estate', 'Bob': 'Silver'}, turn=2))
        self.turn('Alice', 2, ('TRASH', 'Estate', 1, 'HAND', 'Masquerade'), ('PLAY', 'Silver', 1, 'HAND'))
        self.turn('Bob', 2, ('TRASH', 'Estate', 4, 'HAND'))
        self.finish((1, 0))
        self.assert_no_findings()

    def test_check_game_accepts_throne_room(self):
        self.ten_piles('Throne Room', 'Wharf', 'Smithy', 'Secluded Shrine')
        throne = 'Throne Room'
        doubled = lambda card: [('PLAY', throne, 1, 'HAND'), ('PLAY', card, 1, 'HAND', throne), ('PLAY', card, 1, 'IN_PLAY', throne)]
        for turn, card in enumerate((throne, 'Wharf', 'Secluded Shrine', 'Smithy'), start=1):
            self.turn('Alice', turn, ('BUY', card))
            self.turn('Bob', turn, ('BUY', 'Copper'))
        self.turn('Alice', 5, *doubled('Wharf'), ('STAY_IN_PLAY', 'Wharf'), ('STAY_IN_PLAY', throne))
        self.turn('Bob', 5, ('BUY', 'Copper'))
        self.turn('Alice', 6, ('DRAW', 'Copper', 4, 'DECK', 'Wharf'))
        self.turn('Bob', 6, ('BUY', 'Copper'))
        self.turn('Alice', 7, *doubled('Secluded Shrine'), ('STAY_IN_PLAY', 'Secluded Shrine'), ('STAY_IN_PLAY', throne))
        # The Shrine leaves play on Bob's turn, and the Throne Room with it.
        self.turn('Alice', 7, ('GAIN', 'Silver', 1, 'SUPPLY'), active_player='Bob')
        self.turn('Alice', 8, *doubled('Smithy'))
        self.assert_no_findings()

    def test_check_game_accepts_extra_turns(self):
        self.ten_piles('Outpost', 'Wharf', Journey='Event')
        self.turn('Alice', 1, ('PLAY', 'Copper', 4), ('BUY', 'Journey'), ('STAY_IN_PLAY', 'Copper', 4))
        self.turn('Alice', 1, ('PLAY', 'Copper', 2), ('BUY', 'Outpost'), extra_turn=1)
        self.turn('Bob', 1, ('BUY', 'Silver'))
        self.turn('Alice', 2, ('BUY', 'Wharf'))
        self.turn('Bob', 2, ('BUY', 'Silver'))
        self.turn('Alice', 3, ('PLAY', 'Outpost'), ('STAY_IN_PLAY', 'Outpost'))
        self.turn('Alice', 3, ('PLAY', 'Wharf'), ('STAY_IN_PLAY', 'Wharf'), extra_turn=1)
        self.turn('Bob', 3, ('BUY', 'Silver'))
        self.turn('Alice', 4, ('DRAW', 'Copper', 2, 'DECK', 'Wharf'), ('PLAY', 'Outpost'), ('STAY_IN_PLAY', 'Outpost'))
        self.turn('Alice', 4, ('BUY', 'Silver'), extra_turn=1)
        self.turn('Bob', 4, ('BUY', 'Silver'))
        self.finish((3, 3), (1, 1), None)
        self.assert_no_findings()

    def test_check_game_accepts_traits(self):
        self.ten_piles('Smithy', 'Market', 'Wharf', Inherited='Trait', Reckless='Trait', Hasty='Trait', Looting='Event')
        self.add_cards('Sword', rules_text='Loot')
        self.assertIn('Successfully', call('set_kingdom_cards', 'G-1', [], trait_piles={
            'Inherited': 'Smithy', 'Reckless': 'Market', 'Hasty': 'Wharf'}))
        inherit = lambda card: (('GAIN', 'Smithy', 1, 'SUPPLY', 'Inherited'), ('RETURN', card, 1, None, 'Inherited'))
        self.turn('Alice', 1, *inherit('Estate'), ('PLAY', 'Smithy'), ('BUY', 'Market'))
        self.turn('Bob', 1, *inherit('Copper'), ('BUY', 'Wharf', 1, None, None, 'SET_ASIDE'))
        self.turn('Alice', 2, ('PLAY', 'Market'), ('BUY', 'Looting'), ('GAIN', 'Sword', 1, 'NON_SUPPLY', 'Looting'),
                  ('RETURN', 'Market', 1, 'IN_PLAY', 'Reckless'))
        self.turn('Bob', 2, ('PLAY', 'Wharf', 1, 'SET_ASIDE', 'Hasty'), ('STAY_IN_PLAY', 'Wharf'))
        self.turn('Alice', 3, ('PLAY', 'Sword'))
        self.turn('Bob', 3, ('DRAW', 'Copper', 2, 'DECK', 'Wharf'))
        self.finish((2, 3), (2, 1), 'Bob', final_decks={'Alice': {'Copper': 7, 'Estate': 2, 'Smithy': 1, 'Sword': 1},
                                                        'Bob': {'Copper': 6, 'Estate': 3, 'Smithy': 1, 'Wharf': 1}})
        self.assert_no_findings()

    def test_check_game_accepts_divine_wind(self):
        new = [f'New {n}' for n in range(10)]
        self.add_cards(*new)
        self.rising_sun_kingdom('Divine Wind')
        for player in ('Alice', 'Bob'):
            self.turn(player, 1, ('BUY', 'Poet'))
        for player, number in (('Alice', 2), ('Bob', 2), ('Alice', 3), ('Bob', 3)):
            self.turn(player, number, ('PLAY', 'Poet'), ('BUY', 'Card 0'))
        self.turn('Alice', 4, ('PLAY', 'Poet'))
        self.assertIn('Successfully', call('set_kingdom_cards', 'G-1', new, divine_wind=True))
        self.turn('Alice', 4, ('BUY', 'New 0'))
        self.turn('Bob', 4, ('PLAY', 'Card 0'), ('BUY', 'New 1'))
        self.turn('Alice', 5, ('PLAY', 'New 0'))
        self.assert_no_findings()

    def test_check_game_finds_mistakes_that_can_then_be_removed(self):
        self.ten_piles('Smithy', 'Wharf')
        self.add_cards('Chapel')
        self.turn('Alice', 1, ('PLAY', 'Smithy'), ('BUY', 'Wharf'))
        self.turn('Bob', 1, ('BUY', 'Smithy'))
        self.turn('Alice', 2, ('PLAY', 'Wharf'), ('STAY_IN_PLAY', 'Wharf'))
        self.turn('Bob', 2, ('BUY', 'Chapel'))
        self.turn('Alice', 3, ('STAY_IN_PLAY', 'Wharf'))
        self.turn('Alice', 4, ('BUY', 'Smithy', 10))
        self.finish((3, 5), (2, 1), 'Bob', final_decks={'Bob': {'Copper': 7, 'Estate': 3, 'Smithy': 1}})
        result = call('check_game', 'G-1')
        self.assertIn('4 likely mistakes, 3 worth checking', result)
        likely, worth = result.split(oracle.WORTH_CHECKING + ':')
        for text in ('Turn 1, Alice (P001), event_id 1 (PLAY 1x Smithy): Alice could own none by then',
                     'Turn 4, Alice (P001), event_id 8 (BUY 10x Smithy): that makes 11 Smithy taken from a pile of 10',
                     'Turn 2, Bob (P002), event_id 6 (BUY 1x Chapel): Chapel is not in the recorded Kingdom',
                     'Final score, Bob (P002): reported 5 VP, but the saved final deck gives 3'):
            self.assertIn(text, likely)
        self.assertIn('Turn 3, Bob (P002): nothing is recorded for this turn', worth)
        self.assertIn('Turn 3, Alice (P001), event_id 7 (STAY_IN_PLAY 1x Wharf): Wharf was already in play', worth)
        self.assertIn('the saved final deck has 1 fewer Chapel (see event_id 6). Some of their turns are not in the log', worth)
        for player, turn, action, card, quantity, event_id in (('Alice', 1, 'PLAY', 'Smithy', 1, 1), ('Bob', 2, 'BUY', 'Chapel', 1, 6),
                                                               ('Alice', 3, 'STAY_IN_PLAY', 'Wharf', 1, 7), ('Alice', 4, 'BUY', 'Smithy', 10, 8)):
            self.assertIn('Removed one', call('remove_game_event', 'G-1', player, turn, action, card, quantity, event_id=event_id))
        self.turn('Bob', 2, ('BUY', 'Copper'), correction=True)
        self.finish((3, 3), (1, 1), None, final_decks={'Bob': {'Copper': 8, 'Estate': 3, 'Smithy': 1}}, turns_taken={'Alice': 2, 'Bob': 2})
        self.assert_no_findings()

    def test_check_game_says_what_the_log_cannot_tell(self):
        self.ten_piles('Throne Room', 'Smithy', Journey='Event')
        self.turn('Alice', 1, ('BUY', 'Throne Room'), ('BUY', 'Journey'))
        self.turn('Bob', 1, ('BUY', 'Silver'))
        self.turn('Alice', 2, ('BUY', 'Smithy'))
        self.turn('Bob', 2, ('BUY', 'Silver'))
        self.turn('Alice', 3, ('PLAY', 'Throne Room'), ('PLAY', 'Smithy'), ('PLAY', 'Smithy'))
        result = call('check_game', 'G-1')
        self.assertIn('Nothing wrong was found', result)
        self.assertIn('Turn 1, Alice (P001): nothing is recorded for the extra turn from Journey, Mission or Outpost', result)
        self.assertIn('may be a card played again, but no cause was recorded', result)
        self.assertIn('not found', call('check_game', 'G-9'))

    def test_database_rejects_broken_rows(self):
        for row in (('G-1', 'P001', 1, 'PLAY', 'NOPE'), ('G-1', 'P001', 0, 'PLAY', 'B027'),
                    ('G-1', 'P001', 1, 'play', 'B027'), ('G-1', None, 1, 'PLAY', 'B027')):
            with self.subTest(row=row), self.assertRaises(psycopg2.IntegrityError):
                self.run_sql('INSERT INTO gameevents (game_id, player_id, turn_number, action_type, card_id) VALUES (%s, %s, %s, %s, %s)', row)


if __name__ == '__main__':
    unittest.main()
