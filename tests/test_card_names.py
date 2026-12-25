"""Card name spelling variants and lost database connections (offline)."""
import unittest
from unittest.mock import MagicMock, patch
import psycopg2
from test_recording_tools import oracle

CARDS = {'P012': "King's Court", 'B027': 'Copper', 'B031': 'Duchy', 'B025': 'Witch', 'I012': 'Nobles', 'X001': 'Noble'}


class FakeCursor:
    def execute(self, sql, params):
        value = params[0]
        self.rows = [(card_id,) for card_id, name in CARDS.items()
                     if (name.lower() in value if isinstance(value, list) else card_id.lower() == value.lower())]

    def fetchall(self):
        return self.rows


class CardNameTests(unittest.TestCase):
    def test_accepted_spellings(self):
        for given, expected in (('King\u2019s Court', 'P012'), ("king's  court ", 'P012'), ('King`s Courts', 'P012'),
                                ('Coppers', 'B027'), ('COPPERS', 'B027'), ('b027', 'B027'), ('Duchies', 'B031'),
                                ('Witches', 'B025'), ('Nobles', 'I012'), ('Noble', 'X001')):
            with self.subTest(given=given):
                self.assertEqual(oracle.resolve_card_id(FakeCursor(), given), expected)

    def test_unknown_names_still_rejected(self):
        for given in ('Coper', 'Coppersx', 's', ''):
            with self.subTest(given=given), self.assertRaisesRegex(ValueError, 'no registered'):
                oracle.resolve_card_id(FakeCursor(), given)


class ConnectionTests(unittest.TestCase):
    def test_silent_connection_times_out(self):
        conn = MagicMock()
        conn.poll.return_value = psycopg2.extensions.POLL_READ
        with patch.object(oracle.select, 'select', return_value=([], [], [])) as waiting, \
                self.assertRaisesRegex(psycopg2.OperationalError, 'did not respond within 30 seconds'):
            oracle.wait_for_database(conn)
        waiting.assert_called_once_with([conn], [], [], 30)

    def test_responding_connection_continues(self):
        conn = MagicMock()
        conn.poll.side_effect = [psycopg2.extensions.POLL_WRITE, psycopg2.extensions.POLL_READ, psycopg2.extensions.POLL_OK]
        with patch.object(oracle.select, 'select', return_value=([conn], [], [])) as waiting:
            oracle.wait_for_database(conn)
        self.assertEqual(waiting.call_count, 2)


if __name__ == '__main__':
    unittest.main()
