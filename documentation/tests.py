"""No school-form record twice (objective 1): how the rows of an uploaded SF2, SF3 or SF8 go to learners, and the
same form uploaded again after it was saved (documentation/form_uploads.py)."""
from datetime import timedelta

from django.test import SimpleTestCase, TestCase

from academics.models import Section
from demo import fixtures as F
from documentation import form_uploads
from enrollment.models import Enrollment


def row(index, name, enrollment=None, status='matched', **extra):
    return {'index': index, 'name': name, 'status': status, 'enrollment': enrollment, **extra}


class DecideTests(SimpleTestCase):
    def test_two_rows_for_one_learner_are_refused(self):
        result = {'rows': [row(0, 'Dela Cruz, Juan', 501), row(1, 'Cruz, Juan D.', status='unmatched')]}
        plan, problems = form_uploads.decide(result, {'1': '501'})
        self.assertEqual([(r['index'], target) for r, target in plan], [(0, 501)])
        self.assertEqual(problems, ['Duplicated: Cruz, Juan D. and Dela Cruz, Juan are the same learner. '
                                    'Keep one of them and skip the other.'])

    def test_rows_already_in_arms_and_skipped_rows_are_not_saved(self):
        result = {'rows': [row(0, 'A', 501, duplicate=True), row(1, 'B', 502), row(2, 'C', status='unmatched'),
                           row(3, 'D', 503)]}
        plan, problems = form_uploads.decide(result, {'3': 'skip'})
        self.assertEqual([(r['index'], target) for r, target in plan], [(1, 502)])
        self.assertEqual(problems, [])

    def test_the_adviser_can_send_a_matched_row_elsewhere(self):
        result = {'rows': [row(0, 'A', 501), row(1, 'B', 502)]}
        plan, problems = form_uploads.decide(result, {'0': '502', '1': '501'})
        self.assertEqual(sorted((r['index'], target) for r, target in plan), [(0, 502), (1, 501)])
        self.assertEqual(problems, [])


class UploadedAgainTests(TestCase):
    """An SF2, SF3 or SF8 saved, then uploaded again as it was: every row is a duplicate and the file is refused. A row
    that changed since is not a duplicate, so it is saved again."""

    @classmethod
    def setUpTestData(cls):
        cls.sy = F.current_year(F.QUARTERLY)
        cls.adviser = F.people(F.QUARTERLY)['adviser']
        cls.section = Section.objects.filter(school_year=cls.sy, adviser=cls.adviser, is_active=True).order_by('id').first()
        cls.ids = list(Enrollment.objects.filter(section=cls.section, school_year=cls.sy, status__in=('Enrolled', 'Transferred_In'))
                       .order_by('id').values_list('id', flat=True)[:2])
        start = F.periods(cls.sy)[0].date_start
        cls.days = (start.isoformat(), (start + timedelta(days=1)).isoformat())

    def result(self, kind, rows, **extra):
        return {'kind': kind, 'label': kind, 'checks': [], **extra,
                'rows': [dict(r, index=i, name=f'Learner {i}', status='matched', enrollment=e)
                         for i, (e, r) in enumerate(zip(self.ids, rows))]}

    def check(self, kind, rows, changed, **extra):
        self.assertEqual(len(self.ids), 2)
        first = self.result(kind, rows, **extra)
        self.assertEqual(form_uploads.mark_duplicates(first, self.sy), 0, 'not saved yet, so nothing is a duplicate')
        form_uploads.SAVERS[kind](self.section, self.sy, first, [(r, r['enrollment']) for r in first['rows']], self.adviser)

        again = self.result(kind, rows, **extra)
        self.assertEqual(form_uploads.mark_duplicates(again, self.sy), 2)
        self.assertTrue(all(r['duplicate'] for r in again['rows']))
        level, text = again['checks'][0]
        self.assertEqual(level, 'error')
        self.assertTrue(text.startswith(f'Duplicated: everything in this {kind} is already in ARMS'), text)
        self.assertEqual(form_uploads.decide(again, {}), ([], []), 'a duplicate row is never saved again')

        edited = self.result(kind, [rows[0], changed], **extra)
        self.assertEqual(form_uploads.mark_duplicates(edited, self.sy), 1)
        self.assertEqual([r['duplicate'] for r in edited['rows']], [True, False])
        self.assertFalse(edited['checks'], 'a file with something new is not refused')
        plan, problems = form_uploads.decide(edited, {})
        self.assertEqual(([target for _, target in plan], problems), ([self.ids[1]], []))

    def test_sf2_attendance(self):
        first, second = self.days
        start = F.periods(self.sy)[0].date_start
        self.check('SF2', [{'marks': {first: 'Absent', second: 'Late'}, 'absent': 1, 'tardy': 1, 'remarks': ''},
                           {'marks': {first: 'Absent'}, 'absent': 1, 'tardy': 0, 'remarks': ''}],
                   changed={'marks': {first: 'Absent', second: 'Absent'}, 'absent': 2, 'tardy': 0, 'remarks': ''},
                   month=start.month, year=start.year, school_days=20)

    def test_sf3_books(self):
        first, second = self.days
        self.check('SF3', [{'books': [{'title': 'Mathematics 7', 'issued': first, 'returned': ''}], 'remarks': ''},
                           {'books': [{'title': 'Science 7', 'issued': first, 'returned': ''}], 'remarks': ''}],
                   changed={'books': [{'title': 'Science 7', 'issued': first, 'returned': second}], 'remarks': ''})

    def test_sf8_weight_and_height(self):
        self.check('SF8', [{'weight': '41.5', 'height': '1.48', 'bmi_category': 'Normal', 'height_for_age': 'Normal', 'remarks': ''},
                           {'weight': '38.25', 'height': '1.52', 'bmi_category': 'Normal', 'height_for_age': 'Normal', 'remarks': ''}],
                   changed={'weight': '39', 'height': '1.52', 'bmi_category': 'Normal', 'height_for_age': 'Normal', 'remarks': ''},
                   stage='BOSY')
