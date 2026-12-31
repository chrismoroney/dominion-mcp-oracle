"""check_game's rules (offline; the SQL itself is not run, see test_database.py)."""
import unittest
from unittest.mock import MagicMock, patch
from test_recording_tools import oracle, call

BASIC = {'Copper': 'is_treasure', 'Silver': 'is_treasure', 'Gold': 'is_treasure', 'Estate': 'is_victory',
         'Duchy': 'is_victory', 'Province': 'is_victory', 'Curse': None}
KINGDOM = ('Smithy', 'Witch', 'Throne Room', 'Lurker', 'Wharf', 'Masquerade', 'Blockade', 'Market', 'Island', 'Monument')
KINDS = {'Journey': 'Event', 'Looting': 'Event', 'Inherited': 'Trait', 'Reckless': 'Trait', 'Divine Wind': 'Prophecy', 'Sword': 'Loot'}
ADDS, REMOVES = ('BUY', 'GAIN', 'RECEIVE'), ('TRASH', 'RETURN', 'PASS')


def event(player, turn, action, card, quantity=1, zone=None, cause=None, active='', extra=0):
    kind = 'Basic Supply' if card in BASIC else KINDS.get(card)
    sign = 0 if kind == 'Event' or (action == 'TRASH' and zone == 'SUPPLY') else (action in ADDS) - (action in REMOVES)
    return dict(player_id=player, active_player_id=player if active == '' else active, turn_number=turn, extra_turn=extra,
                action_type=action, quantity=quantity, from_zone=zone, card=card, kind=kind, cause=cause, change=sign * quantity,
                is_action=card in KINGDOM and card != 'Island', is_treasure=BASIC.get(card) == 'is_treasure',
                is_victory=BASIC.get(card) == 'is_victory' or card == 'Island')


def pile(name, role=None, trait_pile=None):
    return dict(name=name, rules_text=KINDS.get(name), role=role, trait_pile=trait_pile)


class CheckGameTests(unittest.TestCase):
    def check(self, *events, kingdom=KINGDOM, seats=(1, 2), hands=(), score=None, scores=(3, 3), decks=None):
        """Runs check_game on A's and B's events, numbered from 1. Turns nobody mentions are passed over."""
        events = [dict(row, event_id=number) for number, row in enumerate(events, start=1)]
        roster = [dict(player_id=p, first_name=name, seat_order=seat, score=points)
                  for p, name, seat, points in zip('AB', ('Alice', 'Bob'), seats, scores)]
        order = lambda e: (e['turn_number'], 'AB'.index(e['active_player_id'] or e['player_id']), e['extra_turn'])
        cur, conn = MagicMock(), MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.return_value = {'winning_score': score}

        def fetchall():
            sql, args = cur.execute.call_args.args
            for text, rows in (('FROM gameplayers', roster), ('FROM gamekingdomcards', [
                    row if isinstance(row, dict) else pile(row) for row in kingdom]),
                    ('FROM turnstartinghands', hands), ('ORDER BY e.event_id', events), ("'VP_TOKEN'", [
                        (e['player_id'], e['quantity']) for e in events if e['action_type'] == 'VP_TOKEN']),
                    ('SUM(change)', [(e['player_id'], e['card'], e['change']) for e in events if e['change']]),
                    ('FROM finaldeckcomposition', [(p, card, n) for p, deck in (decks or {}).items() for card, n in deck.items()])):
                if text in sql:
                    return rows
            if 'is_victory FROM cards' in sql:
                return [(name, name, BASIC.get(name) == 'is_victory' or name in ('Island', 'Hall')) for name in args[0]]
            if 'FROM cards' in sql:
                return [(name, name) for name in args[0]]
            raise AssertionError(f'Unexpected SQL: {sql}')
        cur.fetchall.side_effect = fetchall

        def empty_turns(cur, game, turn):
            last = max(map(order, events))
            return [p for i, p in enumerate('AB') if (turn, i) < last[:2] and not any(order(e)[:2] == (turn, i) for e in events)]

        def left(cur, game, player, turn, extra):
            here = (turn, 'AB'.index(player), extra)
            since = max((order(e) for e in events if e['active_player_id'] == player and order(e) < here), default=here)
            found = {}
            for e in events:
                if e['player_id'] == player and since <= order(e) < here and e['action_type'] == 'STAY_IN_PLAY':
                    found[e['card']] = found.get(e['card'], 0) + e['quantity']
            return found
        with patch.object(oracle, 'get_db_connection', return_value=conn), \
                patch.object(oracle, 'resolve_card_id', side_effect=lambda cur, name: name), \
                patch.object(oracle, 'find_empty_turns', side_effect=empty_turns), \
                patch.object(oracle, 'find_empty_extra_turns', return_value=[]), \
                patch.object(oracle, 'count_cards_left_in_play', side_effect=left):
            result = call('check_game', 'G-1')
        conn.set_session.assert_called_once_with(readonly=True)
        conn.commit.assert_not_called()
        conn.close.assert_called_once()
        self.assertNotIn('Analysis failed', result)
        return result

    def groups(self, result):
        """The lines under each heading."""
        found = {}
        for line in result.split('\n'):
            if line.endswith(':') and not line.startswith(' '):
                heading = found.setdefault(line.split(' (not')[0].rstrip(':'), [])
            elif line.startswith('  - '):
                heading.append(line)
        return found

    def assert_only(self, group, text, result):
        found = self.groups(result)
        self.assertEqual(list(found), [group], result)
        self.assertEqual(len(found[group]), 1, result)
        self.assertIn(text, found[group][0])
        self.assertEqual('Nothing wrong was found' in result, group == oracle.UNCLEAR)

    def assert_clean(self, result):
        self.assertIn('Nothing wrong was found', result)
        self.assertEqual(self.groups(result), {}, result)

    LIKELY, WORTH, UNCLEAR = oracle.LIKELY, oracle.WORTH_CHECKING, oracle.UNCLEAR

    # Copies a player could own

    def test_cards_never_owned(self):
        for action in ('PLAY', 'TRASH', 'DISCARD', 'PASS'):
            with self.subTest(action=action):
                result = self.check(event('A', 1, 'BUY', 'Silver'), event('B', 1, action, 'Witch'))
                self.assert_only(self.LIKELY, f'Turn 1, Bob (B), event_id 2 ({action} 1x Witch): Bob could own none', result)

    def test_only_the_first_problem_with_a_card_is_reported(self):
        result = self.check(event('A', 1, 'PLAY', 'Witch'), event('B', 1, 'BUY', 'Silver'), event('A', 2, 'TRASH', 'Witch'))
        self.assert_only(self.LIKELY, 'event_id 1', result)

    def test_too_many_copies(self):
        self.assert_only(self.LIKELY, 'at most 3', self.check(event('A', 1, 'TRASH', 'Estate', 4)))
        self.assert_only(self.LIKELY, 'event_id 2', self.check(event('A', 1, 'TRASH', 'Estate', 2), event('A', 1, 'TRASH', 'Estate', 2)))
        self.assert_only(self.LIKELY, '8 different copies', self.check(event('A', 1, 'PLAY', 'Copper', 8, 'HAND')))
        self.assert_only(self.WORTH, 'at most 7', self.check(event('A', 1, 'PLAY', 'Copper', 8)))
        # Discarded, drawn again after a shuffle, and discarded again.
        self.assert_clean(self.check(event('A', 1, 'DISCARD', 'Estate', 3), event('A', 1, 'DISCARD', 'Estate', 3)))

    def test_card_played_before_it_was_gained(self):
        self.assert_only(self.WORTH, 'recorded after this', self.check(event('A', 1, 'PLAY', 'Smithy'), event('A', 1, 'BUY', 'Smithy')))
        self.assert_only(self.UNCLEAR, 'order is not clear', self.check(
            event('A', 1, 'PLAY', 'Smithy'), event('A', 1, 'GAIN', 'Smithy', cause='Witch')))
        self.assert_clean(self.check(event('A', 1, 'GAIN', 'Smithy'), event('A', 1, 'PLAY', 'Smithy')))

    def test_corrections_added_later_count_for_their_own_turn(self):
        self.assert_clean(self.check(event('A', 1, 'BUY', 'Silver'), event('B', 1, 'BUY', 'Silver'), event('A', 2, 'PLAY', 'Smithy'),
                                     event('A', 1, 'BUY', 'Smithy'), event('B', 1, 'TRASH', 'Silver')))

    def test_replays(self):
        first = [event('A', 1, 'GAIN', 'Throne Room'), event('A', 1, 'GAIN', 'Smithy'), event('A', 1, 'PLAY', 'Throne Room')]
        doubled = [event('A', 1, 'PLAY', 'Smithy', zone=zone, cause='Throne Room') for zone in ('HAND', 'IN_PLAY')]
        self.assert_clean(self.check(*first, *doubled))
        self.assert_clean(self.check(*first, event('A', 1, 'PLAY', 'Smithy', 2, cause='Throne Room')))
        blank = event('A', 1, 'PLAY', 'Smithy')
        self.assert_only(self.UNCLEAR, 'may be a card played again', self.check(*first, blank, blank))
        self.assert_only(self.WORTH, 'at most 1', self.check(event('A', 1, 'GAIN', 'Smithy'), blank, blank))
        # Trashed by the first play, then played again.
        self.assert_clean(self.check(*first, doubled[0], event('A', 1, 'TRASH', 'Smithy', zone='IN_PLAY'), doubled[1]))

    def test_cards_played_without_owning_them(self):
        riverboat = [row for row in KINGDOM if row != 'Market'] + ['Riverboat', pile('Market', role='RIVERBOAT')]
        self.assert_clean(self.check(event('A', 1, 'PLAY', 'Market', zone='SET_ASIDE', cause='Riverboat'),
                                     event('A', 1, 'PLAY', 'Market', zone='IN_PLAY', cause='Daimyo'), kingdom=riverboat))
        self.assert_only(self.UNCLEAR, 'no cause was recorded', self.check(event('A', 1, 'PLAY', 'Market'), kingdom=riverboat))
        self.assert_clean(self.check(event('A', 1, 'PLAY', 'Market', zone='SUPPLY')))

    def test_trashing_from_the_supply(self):
        start = event('A', 1, 'GAIN', 'Lurker'), event('A', 1, 'PLAY', 'Lurker')
        self.assert_clean(self.check(*start, event('A', 1, 'TRASH', 'Witch', zone='SUPPLY', cause='Lurker')))
        blank = event('A', 1, 'TRASH', 'Witch')
        self.assert_only(self.UNCLEAR, 'from_zone was not recorded', self.check(*start, blank))
        # They still own the Witch if it was one from the Supply that was trashed.
        owned = self.check(event('A', 1, 'GAIN', 'Witch'), *start, blank, event('B', 1, 'BUY', 'Silver'), event('A', 2, 'PLAY', 'Witch'))
        self.assert_only(self.UNCLEAR, 'event_id 6', owned)

    def test_inherited(self):
        kingdom = [*KINGDOM, pile('Inherited', trait_pile='Smithy')]
        play = event('A', 1, 'PLAY', 'Smithy')
        self.assert_clean(self.check(event('A', 1, 'GAIN', 'Smithy', cause='Inherited'),
                                     event('A', 1, 'RETURN', 'Estate', cause='Inherited'), play, kingdom=kingdom))
        self.assert_only(self.UNCLEAR, 'Inherited may have put it', self.check(play, kingdom=kingdom))

    # Piles and the Kingdom

    def test_pile_sizes(self):
        def size(card, players, kind=None):
            return oracle.pile_size(dict(event('A', 1, 'BUY', card), **({'kind': kind} if kind else {})), players)
        for players, province, estate, curse, copper in ((2, 8, 8, 10, 46), (3, 12, 12, 20, 39), (4, 12, 12, 30, 32),
                                                         (5, 15, 12, 40, 85), (6, 18, 12, 50, 78)):
            self.assertEqual([size(card, players) for card in ('Province', 'Estate', 'Curse', 'Copper')],
                             [province, estate, curse, copper])
        self.assertEqual((size('Smithy', 2), size('Island', 2), size('Island', 3), size('Unknown', 2)), (10, 8, 12, 12))
        self.assertEqual((size('Sword', 2), size('Journey', 2), size('Smithy', 7)), (2, None, None))

    def test_more_gained_than_the_pile_holds(self):
        eight = event('A', 1, 'BUY', 'Province', 8)
        self.assert_clean(self.check(eight))
        self.assert_only(self.LIKELY, 'event_id 2 (BUY 1x Province): that makes 9 Province taken from a pile of 8',
                         self.check(eight, event('B', 1, 'BUY', 'Province')))
        ten = event('A', 1, 'BUY', 'Smithy', 10)
        self.assert_clean(self.check(ten, event('A', 1, 'RETURN', 'Smithy'), event('B', 1, 'BUY', 'Smithy')))
        trash = event('A', 1, 'TRASH', 'Smithy', zone='HAND')
        self.assert_clean(self.check(ten, trash, event('B', 1, 'GAIN', 'Smithy', zone='TRASH')))
        self.assert_only(self.UNCLEAR, 'gained from the trash', self.check(ten, trash, event('B', 1, 'GAIN', 'Smithy')))
        self.assert_only(self.LIKELY, 'taken from a pile of 10', self.check(ten, event('B', 1, 'GAIN', 'Smithy')))
        self.assert_only(self.LIKELY, 'pile of 2', self.check(event('A', 1, 'GAIN', 'Sword', 3, 'NON_SUPPLY')))

    def test_cards_outside_the_kingdom(self):
        buy = event('A', 1, 'BUY', 'Chapel')
        self.assert_only(self.LIKELY, 'event_id 1 (BUY 1x Chapel): Chapel is not in the recorded Kingdom', self.check(buy))
        self.assert_only(self.WORTH, 'Chapel is not', self.check(event('A', 1, 'GAIN', 'Chapel')))
        self.assert_clean(self.check(event('A', 1, 'GAIN', 'Chapel', zone='NON_SUPPLY')))
        self.assert_only(self.UNCLEAR, 'only 9 Kingdom cards are recorded', self.check(buy, kingdom=KINGDOM[:9]))
        self.assert_only(self.UNCLEAR, 'the Kingdom is not recorded', self.check(buy, kingdom=()))
        self.assert_only(self.WORTH, 'the Event Looting', self.check(event('A', 1, 'BUY', 'Looting')))
        self.assert_clean(self.check(event('A', 1, 'BUY', 'Looting'), kingdom=[*KINGDOM, 'Looting']))

    def test_divine_wind_piles(self):
        old = [*KINGDOM, 'Divine Wind']
        new = [pile(f'New {n}', role='DIVINE_WIND') for n in range(10)]
        self.assert_clean(self.check(event('A', 1, 'BUY', 'New 1'), kingdom=[*old, *new]))
        self.assert_only(self.UNCLEAR, 'only 4 of the ten new piles', self.check(event('A', 1, 'BUY', 'New 9'), kingdom=[*old, *new[:4]]))

    # Turns

    def turns(self, *order, **kwargs):
        return self.check(*(event(player, turn, 'BUY', 'Silver') for player, turn in order), **kwargs)

    def test_turns(self):
        self.assert_clean(self.turns(('A', 1), ('B', 1), ('A', 2), ('B', 2), ('A', 3)))
        self.assert_only(self.WORTH, 'Turn 2, Bob (B): nothing is recorded for this turn. Either it was not logged or they had no '
                         'cards in hand. Play went on with event_id 4', self.turns(('A', 1), ('B', 1), ('A', 2), ('A', 3), ('B', 3)))
        self.assert_only(self.WORTH, 'Turn 2, Bob (B): this turn, from event_id 5, was recorded after Turn 3 of Alice (A)',
                         self.turns(('A', 1), ('B', 1), ('A', 2), ('A', 3), ('B', 2), ('B', 3)))

    def test_missing_turn_that_may_have_had_an_empty_hand(self):
        result = self.check(event('A', 1, 'BUY', 'Silver'), event('B', 1, 'BUY', 'Silver'),
                            event('B', 2, 'DISCARD', 'Copper', active='A'), event('A', 3, 'BUY', 'Silver'))
        self.assert_only(self.UNCLEAR, 'Turn 2, Bob', result)

    def test_cards_from_a_missing_turn_are_not_a_mistake(self):
        found = self.groups(self.check(event('A', 1, 'BUY', 'Silver'), event('A', 2, 'BUY', 'Silver'), event('B', 2, 'PLAY', 'Smithy')))
        self.assertEqual(list(found), [self.WORTH, self.UNCLEAR])
        self.assertIn('earlier turns are not in the log', found[self.UNCLEAR][0])

    def test_turns_without_the_details_to_check_them(self):
        self.assert_only(self.UNCLEAR, 'seating order is not recorded', self.turns(('B', 1), ('A', 1), ('A', 3), seats=(None, None)))
        self.assert_only(self.UNCLEAR, 'whose turn it was', self.check(
            event('A', 1, 'BUY', 'Silver', active=None), event('A', 3, 'BUY', 'Silver', active=None)))

    # Cards in play

    def wharf(self, *second_turn, stays=('Wharf',), **kwargs):
        return self.check(event('A', 1, 'GAIN', 'Wharf'), event('A', 1, 'PLAY', 'Wharf'),
                          *(event('A', 1, 'STAY_IN_PLAY', card) for card in stays), event('B', 1, 'BUY', 'Silver'),
                          event('A', 2, 'DRAW', 'Copper', 2, cause='Wharf'), *second_turn, **kwargs)

    def test_cards_shown_in_play(self):
        self.assert_clean(self.wharf(hands=[(2, 'A', 0, 'Copper', 5)]))
        stay = event('A', 2, 'STAY_IN_PLAY', 'Wharf')
        self.assert_only(self.WORTH, 'event_id 6 (STAY_IN_PLAY 1x Wharf): Wharf was already in play when Turn 2 began', self.wharf(stay))
        self.assert_clean(self.wharf(event('A', 2, 'GAIN', 'Wharf'), event('A', 2, 'PLAY', 'Wharf'), stay))
        self.assert_only(self.WORTH, "1 more was in that turn's starting hand and they owned only 1",
                         self.wharf(hands=[(2, 'A', 0, 'Wharf', 1)]))
        self.assert_only(self.WORTH, '2 still shown in play on Turn 2, but they owned 1', self.wharf(stays=('Wharf', 'Wharf')))
        self.assert_only(self.LIKELY, 'Copper is always discarded', self.wharf(stays=('Wharf', 'Copper')))

    def test_journey_keeps_everything_in_play(self):
        kingdom = [*KINGDOM, 'Journey']
        self.assert_clean(self.check(event('A', 1, 'PLAY', 'Copper', 4), event('A', 1, 'BUY', 'Journey'),
                                     event('A', 1, 'STAY_IN_PLAY', 'Copper', 4), event('A', 1, 'BUY', 'Silver', extra=1), kingdom=kingdom))

    def test_throne_room_left_in_play(self):
        def throne(*stays):
            return self.check(event('A', 1, 'GAIN', 'Throne Room'), event('A', 1, 'GAIN', 'Wharf'), event('A', 1, 'PLAY', 'Throne Room'),
                              *(event('A', 1, 'STAY_IN_PLAY', card) for card in stays), event('B', 1, 'BUY', 'Silver'),
                              event('A', 2, 'BUY', 'Silver'))
        self.assert_clean(throne('Throne Room', 'Wharf'))
        self.assert_only(self.WORTH, 'no other card is recorded as staying in play', throne('Throne Room'))

    # Final results

    def finished(self, *events, **kwargs):
        return self.check(event('A', 1, 'BUY', 'Duchy'), event('B', 1, 'BUY', 'Silver'), *events, score=6, **kwargs)

    def test_final_results(self):
        self.assertIn('no final results yet', self.check(event('A', 1, 'BUY', 'Silver')))
        alice, bob = {'Copper': 7, 'Estate': 3, 'Duchy': 1}, {'Copper': 7, 'Estate': 3, 'Silver': 1}
        self.assert_clean(self.finished(scores=(6, 3)))
        self.assert_clean(self.finished(scores=(6, 3), decks={'A': alice, 'B': bob}))
        self.assert_only(self.LIKELY, 'Final score, Alice (A): reported 9 VP, but the deck calculated from the log gives 6',
                         self.finished(scores=(9, 3)))
        self.assert_only(self.LIKELY, 'Final deck, Alice (A): compared with the log, the saved final deck has 1 fewer Duchy '
                         '(see event_id 1); 1 more Gold.',
                         self.finished(scores=(3, 3), decks={'A': {'Copper': 7, 'Estate': 3, 'Gold': 1}, 'B': bob}))

    def test_final_results_the_log_cannot_settle(self):
        self.assert_only(self.UNCLEAR, 'no victory tokens were recorded', self.finished(event('B', 1, 'BUY', 'Monument'), scores=(6, 5)))
        self.assert_only(self.UNCLEAR, 'value of Hall is not known',
                         self.finished(event('B', 1, 'BUY', 'Hall'), scores=(6, 5), kingdom=[*KINGDOM[:9], 'Hall']))
        self.assert_clean(self.finished(event('B', 1, 'BUY', 'Monument'), event('B', 1, 'VP_TOKEN', 'Monument', 2), scores=(6, 5)))

    def test_missing_or_empty_game(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        with patch.object(oracle, 'get_db_connection', return_value=conn):
            cur.fetchone.return_value = None
            self.assertEqual(call('check_game', 'G-9'), 'Game G-9 was not found.')
            cur.fetchone.return_value, cur.fetchall.return_value = {'winning_score': None}, []
            self.assertIn('nothing to check', call('check_game', 'G-1'))


if __name__ == '__main__':
    unittest.main()
