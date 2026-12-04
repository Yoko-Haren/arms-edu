"""The demo schools the test runner builds in the test database (core/testing.py, manage.py seed_demo)."""
from django.test import TestCase

from academics.models import School
from accounts.models import UserProfile

QUARTERLY, TERMS = 'DEMO-ARMS', 'DEMO-TERM'


class DemoSchoolsTests(TestCase):
    def test_both_demo_schools_have_every_school_role(self):
        for school_id in (QUARTERLY, TERMS):
            school = School.objects.get(school_id=school_id)
            roles = set(UserProfile.objects.filter(school=school, is_active=True).values_list('role', flat=True))
            self.assertTrue({'teacher', 'registrar', 'schoolhead'} <= roles, (school_id, roles))

    def test_each_demo_school_follows_its_grading_system(self):
        self.assertEqual(School.objects.get(school_id=QUARTERLY).period_type, 'QUARTERLY')
        self.assertEqual(School.objects.get(school_id=TERMS).period_type, 'TRIMESTRAL')
        self.assertEqual(School.objects.get(school_id=TERMS).grading_policy, 'DO15_2026')
