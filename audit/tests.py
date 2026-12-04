"""The audit trail's hash chain (audit/trail.py): each entry's SHA-256 covers the one before, so changing or removing
an entry shows. The hash itself needs no database."""
from datetime import datetime, timezone as tz

from django.test import SimpleTestCase

from audit.trail import chain_hash

GENESIS = '0' * 64
WHEN = datetime(2026, 11, 27, 9, 0, 0, tzinfo=tz.utc)


class ChainHashTests(SimpleTestCase):
    def entry(self, **changes):
        values = {'prev': GENESIS, 'timestamp': WHEN, 'user_id': 7, 'action_type': 'UPDATE', 'resource_id': '42',
                  'details': {'grade': 85, 'field': 'transmuted_grade'}}
        values.update(changes)
        return chain_hash(**values)

    def test_the_same_entry_gives_the_same_hash(self):
        self.assertEqual(self.entry(), self.entry())
        self.assertRegex(self.entry(), r'^[0-9a-f]{64}$')

    def test_detail_order_does_not_matter(self):
        self.assertEqual(self.entry(details={'grade': 85, 'field': 'transmuted_grade'}),
                         self.entry(details={'field': 'transmuted_grade', 'grade': 85}))

    def test_every_part_of_an_entry_is_covered(self):
        changed = {'prev': 'f' * 64, 'timestamp': WHEN.replace(microsecond=1), 'user_id': 8, 'action_type': 'DELETE',
                   'resource_id': '43', 'details': {'grade': 95, 'field': 'transmuted_grade'}}
        for name, value in changed.items():
            with self.subTest(name):
                self.assertNotEqual(self.entry(**{name: value}), self.entry())

    def test_empty_values_hash_as_empty(self):
        self.assertEqual(self.entry(user_id=None, resource_id=None, details=None),
                         self.entry(user_id='', resource_id='', details={}))
