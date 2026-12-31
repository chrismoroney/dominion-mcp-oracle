"""start_smart_game must never create players without confirmation (offline)."""
import unittest
from unittest.mock import MagicMock, patch
from test_recording_tools import oracle, call

PLAYERS = {'P001': 'Alice', 'P002': 'Bob'}
ALIASES = {'Bobby': 'P002'}


def start(names, uses_platinum_colony=False, **kwargs):
    return call('start_smart_game', names, uses_platinum_colony, **kwargs)


class FakeCursor:
    """Answers player lookups from the fixtures above and records inserts."""

    def __init__(self):
        self.inserts = []
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=()):
        value = params[0].lower() if params else None
        if sql.startswith('INSERT'):
            self.inserts.append((sql.split()[2], params))
        elif 'STRING_AGG' in sql:
            self.rows = [(pid, name, ', '.join(a for a, p in ALIASES.items() if p == pid) or None)
                         for pid, name in PLAYERS.items()]
        elif 'FROM player_aliases' in sql:
            self.rows = [(p,) for a, p in ALIASES.items() if a.lower() == value]
        elif 'LOWER(first_name)' in sql:
            self.rows = [(p,) for p, n in PLAYERS.items() if n.lower() == value]
        elif 'FROM players' in sql:
            self.rows = [(p,) for p in PLAYERS if p.lower() == value]
        elif 'FROM games' in sql:
            self.rows = [('G-523',)]
        else:
            raise AssertionError(f'Unexpected SQL: {sql}')

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class StartGameTests(unittest.TestCase):
    def setUp(self):
        self.cur = FakeCursor()
        self.conn = MagicMock()
        self.conn.cursor.return_value = self.cur
        patcher = patch.object(oracle, 'get_db_connection', return_value=self.conn)
        patcher.start()
        self.addCleanup(patcher.stop)

    def roster(self):
        return [p[1] for table, p in self.cur.inserts if table == 'gameplayers']

    def created(self):
        return [p for table, p in self.cur.inserts if table == 'players']

    def assert_nothing_written(self):
        self.assertEqual(self.cur.inserts, [])
        self.conn.commit.assert_not_called()

    def test_known_name_alias_and_id_start_game_without_registration(self):
        for second in ('Bob', 'bobby', 'p002', ' Bob '):
            with self.subTest(second=second):
                self.cur.inserts.clear()
                self.assertIn('started game G-524', start(['Alice', second]))
                self.assertEqual(self.roster(), ['P001', 'P002'])
                self.assertEqual([p[2] for table, p in self.cur.inserts if table == 'gameplayers'], [1, 2])
                self.assertEqual(self.created(), [])

    def test_platinum_colony_must_be_answered_and_is_saved(self):
        with self.assertRaises(TypeError):
            call('start_smart_game', ['Alice', 'Bob'])
        for uses, text in ((True, 'Platinum and Colony: in use.'), (False, 'Platinum and Colony: not in use.')):
            self.cur.inserts.clear()
            self.assertIn(text, start(['Alice', 'Bob'], uses))
            self.assertEqual([p[3] for table, p in self.cur.inserts if table == 'games'], [uses])

    def test_test_game_is_optional_and_saved(self):
        for kwargs, saved in (({}, False), ({'test_game': False}, False), ({'test_game': True}, True)):
            with self.subTest(kwargs=kwargs):
                self.cur.inserts.clear()
                self.assertEqual('This is a test game' in start(['Alice', 'Bob'], **kwargs), saved)
                self.assertEqual([p[-1] for table, p in self.cur.inserts if table == 'games'], [saved])

    def test_unknown_name_writes_nothing_and_lists_players(self):
        result = start(['Alice', 'Bbo'])
        self.assertIn('unrecognized player(s): Bbo', result)
        self.assertIn('Bob (P002), also known as: Bobby', result)
        self.assert_nothing_written()

    def test_unknown_id_is_not_trusted(self):
        for identifier in ('P_BOB', 'P099'):
            with self.subTest(identifier=identifier):
                self.assertIn('unrecognized', start(['Alice', identifier]))
                self.assert_nothing_written()

    def test_one_unconfirmed_name_blocks_confirmed_ones(self):
        result = start(['Zed', 'Bbo'], new_players=['Zed'])
        self.assertIn('unrecognized player(s): Bbo.', result)
        self.assert_nothing_written()

    def test_confirmed_new_player_is_registered(self):
        result = start(['Alice', 'Mary Ann'], new_players=['mary ann'])
        self.assertIn('Registered new player(s): Mary Ann', result)
        self.assertEqual(self.created(), [('P_MARY_ANN', 'Mary Ann')])
        self.assertEqual(self.roster(), ['P001', 'P_MARY_ANN'])
        self.conn.commit.assert_called_once()

    def test_confirming_an_existing_player_does_not_duplicate_them(self):
        start(['Alice', 'Bobby'], new_players=['Bobby'])
        self.assertEqual(self.created(), [])
        self.assertEqual(self.roster(), ['P001', 'P002'])

    def test_same_person_twice_rejected(self):
        self.assertIn('same player', start(['Bob', 'Bobby']))
        self.assert_nothing_written()

    def test_invalid_input_rejected_before_database_access(self):
        self.assertIn('must also appear', start(['Alice'], new_players=['Zed']))
        self.assertIn('blank', start(['Alice', ' ']))
        oracle.get_db_connection.assert_not_called()


if __name__ == '__main__':
    unittest.main()
