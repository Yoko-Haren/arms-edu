"""No grade twice from an e-class record or a grade CSV (objective 1): teachers/records.py. No database needed."""
from decimal import Decimal as D
from types import SimpleNamespace

from django.test import SimpleTestCase

from teachers import records

TERM_1 = SimpleNamespace(quarter_label='T1', quarter_number=1)


def row(number, enrollment, quarterly, initial=None, status='matched', **extra):
    return {'row': number, 'name': f'Learner {number}', 'status': status, 'enrollment': enrollment,
            'quarterly': quarterly, 'initial': initial, 'errors': [], **extra}


def saved(transmuted, initial=None):
    return {'transmuted_grade': D(str(transmuted)), 'initial_grade': D(str(initial)) if initial is not None else None}


class MarkDuplicatesTests(SimpleTestCase):
    def test_a_second_row_for_the_same_learner_is_refused(self):
        result = {'rows': [row(12, 501, 88), row(13, 501, 90)], 'checks': []}
        records._mark_duplicates(result, {}, TERM_1)
        self.assertEqual(result['rows'][0]['errors'], [])
        self.assertEqual(result['rows'][1]['errors'], ["Duplicated: row 12 of this file is already this learner's."])
        self.assertEqual(result['checks'], [])

    def test_a_grade_already_saved_is_a_duplicate_and_a_file_of_only_those_is_refused(self):
        result = {'rows': [row(12, 501, 88, D('83.50')), row(13, 502, 75)], 'checks': []}
        records._mark_duplicates(result, {501: saved(88, '83.50'), 502: saved(75)}, TERM_1)
        self.assertTrue(all(r.get('duplicate') for r in result['rows']))
        self.assertEqual(result['duplicates'], 2)
        level, text = result['checks'][0]
        self.assertEqual(level, 'error')
        self.assertTrue(text.startswith('Duplicated: every grade in this file is already in ARMS for Term 1'))

    def test_a_changed_grade_is_not_a_duplicate(self):
        result = {'rows': [row(12, 501, 88, D('83.50')), row(13, 502, 80)], 'checks': []}
        records._mark_duplicates(result, {501: saved(88, '83.50'), 502: saved(79)}, TERM_1)
        self.assertEqual([bool(r.get('duplicate')) for r in result['rows']], [True, False])
        self.assertEqual((result['duplicates'], result['checks']), (1, []))

    def test_a_different_initial_grade_is_a_change(self):
        result = {'rows': [row(12, 501, 88, D('84.00'))], 'checks': []}
        records._mark_duplicates(result, {501: saved(88, '83.50')}, TERM_1)
        self.assertFalse(result['rows'][0].get('duplicate'))

    def test_unmatched_and_ungraded_rows_are_left_alone(self):
        result = {'rows': [row(12, None, 88, status='unmatched'), row(13, 501, None), row(14, 501, 90)], 'checks': []}
        records._mark_duplicates(result, {}, TERM_1)
        self.assertEqual([r['errors'] for r in result['rows']], [[], [], []])


class DecideTests(SimpleTestCase):
    """The teacher settles the rows ARMS could not match; two rows may never go to one learner."""

    def result(self, *rows):
        return {'roster': [{'id': 501}, {'id': 502}], 'rows': list(rows)}

    def test_two_rows_chosen_for_one_learner(self):
        plan, problems = records.decide(self.result(row(12, 501, 88), row(13, None, 90, status='unmatched')), {'13': '501'})
        self.assertEqual([(r['row'], target) for r, target in plan], [(12, 501)])
        self.assertEqual(problems, ['Duplicated: rows 12 and 13 are the same learner. Keep one and skip the other.'])

    def test_duplicates_errors_and_skipped_rows_are_not_saved(self):
        plan, problems = records.decide(self.result(
            row(12, 501, 88, duplicate=True), row(13, 502, 80, errors=['bad']), row(14, 502, 85), row(15, 501, 70)),
            {'15': 'skip'})
        self.assertEqual([(r['row'], target) for r, target in plan], [(14, 502)])
        self.assertEqual(problems, [])

    def test_a_learner_outside_the_class_or_no_choice(self):
        plan, problems = records.decide(self.result(row(12, None, 88, status='unmatched'),
                                                    row(13, None, 90, status='unmatched')), {'12': '999'})
        self.assertEqual(plan, [])
        self.assertEqual(problems, ['Row 12 (Learner 12): that learner is not in this class.',
                                    'Row 13 (Learner 13): choose the learner or skip the row.'])
