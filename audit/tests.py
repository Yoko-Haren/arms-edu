"""The audit trail's hash chain (audit/trail.py): each entry's SHA-256 covers the one before, so changing or removing
an entry shows. The hash itself needs no database; writing and checking the chain do."""
from datetime import datetime, timezone as tz

from django.test import SimpleTestCase, TestCase

from audit import trail
from audit.models import ActivityLog
from audit.trail import chain_hash
from demo import fixtures as F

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


class TrailTests(TestCase):
    """trail.write chains each entry to the one before; trail.verify finds the first entry that does not fit."""

    def setUp(self):
        ActivityLog.unguarded.all().delete()                # each test starts the trail afresh (rolled back after)

    def entries(self, count, start=0):
        return [{'user_id': None, 'user_name': 'Tester', 'user_role': 'registrar', 'action_type': 'DATA_EDITED',
                 'resource_type': 'Learner', 'resource_id': str(i), 'affected_student_id': None,
                 'details': {'action': 'Edited', 'record_type': 'Learner', 'record': f'Learner {i}'},
                 'ip_address': '127.0.0.1', 'user_agent': 'tests'} for i in range(start, start + count)]

    def logs(self):
        return list(ActivityLog.objects.order_by('timestamp', 'pk'))

    def test_entries_are_chained_in_the_order_written(self):
        trail.write(self.entries(3))
        trail.write(self.entries(2, start=3))
        logs = self.logs()
        self.assertEqual([log.resource_id for log in logs], ['0', '1', '2', '3', '4'])
        self.assertEqual(logs[0].prev_blockchain_hash, GENESIS)
        for before, after in zip(logs, logs[1:]):
            self.assertEqual(after.prev_blockchain_hash, before.blockchain_hash)
            self.assertLess(before.timestamp, after.timestamp)
        self.assertEqual(trail.verify(), (5, None))
        self.assertEqual(trail.verify(limit=2), (2, None))

    def test_an_edited_entry_breaks_the_chain(self):
        trail.write(self.entries(4))
        logs = self.logs()
        ActivityLog.unguarded.filter(pk=logs[2].pk).update(details_json={'action': 'Edited', 'record': 'Someone else'})
        self.assertEqual(trail.verify(), (2, logs[2].pk))

    def test_a_removed_entry_breaks_the_chain(self):
        trail.write(self.entries(4))
        logs = self.logs()
        ActivityLog.unguarded.filter(pk=logs[1].pk).delete()
        self.assertEqual(trail.verify(), (1, logs[2].pk))

    def test_signing_in_is_on_the_trail(self):
        user = F.people(F.QUARTERLY)['registrar']
        self.client.force_login(user)
        log = ActivityLog.objects.get()
        self.assertEqual((log.action_type, log.user_id, log.user_role), ('LOGIN_SUCCESS', user.id, 'registrar'))
        self.assertEqual(trail.verify(), (1, None))

    def test_a_failed_sign_in_is_on_the_trail(self):
        self.assertFalse(self.client.login(username='nobody@example.test', password='wrong'))
        log = ActivityLog.objects.get()
        self.assertEqual((log.action_type, log.user_id), ('LOGIN_FAILED', None))
        self.assertEqual(log.details_json['username'], 'nobody@example.test')
        self.assertEqual(trail.verify(), (1, None))
