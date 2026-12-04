"""No school-form record twice (objective 1): how the rows of an uploaded SF2, SF3 or SF8 go to learners
(documentation/form_uploads.py). No database needed."""
from django.test import SimpleTestCase

from documentation import form_uploads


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
