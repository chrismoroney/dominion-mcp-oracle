"""Catalog integrity tests using offline database mocks."""
import unittest
from unittest.mock import MagicMock, patch
from test_recording_tools import oracle, call


class CardCatalogTests(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.cur.fetchall.return_value = []
        self.get_conn = patch.object(oracle, 'get_db_connection', return_value=self.conn)
        self.get_conn.start()
        self.addCleanup(self.get_conn.stop)

    def test_name_as_id_rejected_before_database_access(self):
        self.assertIn('Invalid card ID', call('register_cards', {'Cellar': 'Cellar'}, 'Base'))
        oracle.get_db_connection.assert_not_called()

    def test_explicit_id_is_used_and_normalized(self):
        self.assertIn('Registered 1', call('register_cards', {' b027 ': ' Copper '}, 'Base'))
        self.assertEqual(self.cur.execute.call_args.args[1], ('B027', 'Copper', 'Base'))
        self.conn.commit.assert_called_once()

    def test_identical_registration_skipped(self):
        self.cur.fetchall.return_value = [('B027', 'Copper', 'Base')]
        self.assertIn('skipped 1', call('register_cards', {'B027': 'Copper'}, 'Base'))
        self.assertFalse(any('INSERT' in c.args[0] for c in self.cur.execute.call_args_list))

    def test_duplicate_name_or_conflicting_id_rejected(self):
        for row in [('B004', 'Cellar', 'Base'), ('B999', 'Smithy', 'Base'), ('Cellar', 'Cellar', 'Base')]:
            with self.subTest(row=row):
                self.conn.reset_mock()
                self.cur.fetchall.return_value = [row]
                self.assertIn('conflicts', call('register_cards', {'B999': 'Cellar'}, 'Base'))
                self.conn.commit.assert_not_called()
                self.conn.rollback.assert_called_once()

    def test_later_conflict_rolls_back_entire_batch(self):
        self.cur.fetchall.side_effect = [[], [('B027', 'Copper', 'Base')]]
        self.assertIn('conflicts', call('register_cards', {'B004': 'Cellar', 'B999': 'Copper'}, 'Base'))
        self.conn.rollback.assert_called_once()
        self.conn.commit.assert_not_called()

    def test_normalized_duplicate_batch_rejected(self):
        self.assertIn('Duplicate ID', call('register_cards', {'B004': 'Cellar', 'b004': 'Other'}, 'Base'))
        oracle.get_db_connection.assert_not_called()

    def test_resolution_prefers_explicit_id(self):
        cur = MagicMock()
        cur.fetchall.return_value = [('B027',)]
        self.assertEqual(oracle.resolve_card_id(cur, 'B027'), 'B027')
        self.assertEqual(cur.execute.call_count, 1)

    def test_resolution_filters_out_legacy_ids(self):
        cur = MagicMock()
        cur.fetchall.side_effect = [[], [('B004',)]]
        self.assertEqual(oracle.resolve_card_id(cur, 'Cellar'), 'B004')
        for c in cur.execute.call_args_list:
            self.assertIn("card_id ~ '^[A-Za-z]+[0-9]+$'", c.args[0])

    def test_ambiguous_and_missing_names_fail(self):
        for matches in ([], [('B004',), ('X004',)]):
            cur = MagicMock()
            cur.fetchall.side_effect = [[], matches]
            with self.assertRaises(ValueError):
                oracle.resolve_card_id(cur, 'Cellar')
