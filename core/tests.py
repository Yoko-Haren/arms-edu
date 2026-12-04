"""The grading rules of both DepEd orders (core/grading_policy.py), periods and their views (core/periods.py), and the
test runner's refusal of a database that is not local (core/testing.py). No database needed."""
from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from core import grading_policy as GP
from core import periods as P
from core.testing import check_local


def school(policy):
    return SimpleNamespace(grading_policy=policy)


class GradingPolicyTests(SimpleTestCase):
    def tearDown(self):
        GP.activate(school(GP.DEFAULT))

    def names(self, policy, grades):
        GP.activate(school(policy))
        return [GP.level_of(g)['name'] for g in grades]

    def test_do8_descriptors_at_their_boundaries(self):
        self.assertEqual(self.names(GP.DO8_2015, [100, 90, 89.9, 85, 80, 75, 74.9, 60]), [
            'Outstanding', 'Outstanding', 'Very Satisfactory', 'Very Satisfactory', 'Satisfactory',
            'Fairly Satisfactory', 'Did Not Meet Expectations', 'Did Not Meet Expectations'])

    def test_do15_levels_at_their_boundaries(self):
        self.assertEqual(self.names(GP.DO15_2026, [100, 90, 89.9, 80, 79, 75, 74, 65, 64.9, 60]), [
            'Advancing', 'Advancing', 'Benchmarking', 'Benchmarking', 'Connecting', 'Connecting', 'Developing',
            'Developing', 'Emerging', 'Emerging'])

    def test_passing_is_75_under_both_orders(self):
        for policy in (GP.DO8_2015, GP.DO15_2026):
            GP.activate(school(policy))
            self.assertTrue(GP.level_of(75)['passing'], policy)
            self.assertFalse(GP.level_of(74)['passing'], policy)

    def test_no_grade_has_no_level(self):
        self.assertIsNone(GP.level_of(None))

    def test_both_orders_keep_the_same_five_slots(self):
        slots = [lv['key'] for lv in GP.POLICIES[GP.DO8_2015]['levels']]
        self.assertEqual(slots, [lv['key'] for lv in GP.POLICIES[GP.DO15_2026]['levels']])
        self.assertEqual(slots, ['advanced', 'proficient', 'approaching', 'developing', 'beginning'])

    def test_a_school_without_a_known_order_follows_do8(self):
        self.assertEqual(GP.key_of(school(None)), GP.DO8_2015)
        self.assertEqual(GP.key_of(school('SOMETHING_ELSE')), GP.DO8_2015)
        self.assertEqual(GP.key_of(school(GP.DO15_2026)), GP.DO15_2026)

    def test_components_are_named_by_the_order(self):
        GP.activate(school(GP.DO15_2026))
        self.assertEqual([a for _, _, a in GP.components()], ['WW', 'PT', 'EX'])
        GP.activate(school(GP.DO8_2015))
        self.assertEqual([a for _, _, a in GP.components()], ['WW', 'PT', 'QA'])

    def test_do8_honors_need_every_area_passed(self):
        rules = GP.POLICIES[GP.DO8_2015]
        self.assertEqual(GP.award_of(98, 90, rules), ('highest', 'With Highest Honors'))
        self.assertEqual(GP.award_of(95, 75, rules), ('high', 'With High Honors'))
        self.assertEqual(GP.award_of(90, 75, rules), ('honors', 'With Honors'))
        self.assertIsNone(GP.award_of(89, 90, rules))
        self.assertIsNone(GP.award_of(97, 74, rules))           # a failed learning area: no honors

    def test_do15_award_needs_no_final_grade_below_80(self):
        rules = GP.POLICIES[GP.DO15_2026]
        self.assertEqual(GP.award_of(90, 80, rules), ('excellence', 'Academic Excellence Award'))
        self.assertIsNone(GP.award_of(95, 79, rules))
        self.assertIsNone(GP.award_of(89, 95, rules))
        self.assertIsNone(GP.award_of(None, 95, rules))

    def test_whole_rounds_halves_up(self):
        self.assertEqual([GP.whole(v) for v in (89.5, 89.49, 74.5, 100)], [90, 89, 75, 100])
        self.assertIsNone(GP.whole(None))


def periods(prefix, count):
    return [SimpleNamespace(id=i, quarter_number=i, quarter_label=f'{prefix}{i}') for i in range(1, count + 1)]


class FinalGradeTests(SimpleTestCase):
    def test_rounded_mean_of_every_period(self):
        self.assertEqual(P.final_grade([85, 86, 88], 3), 86)
        self.assertEqual(P.final_grade([80, 84, 90, 91], 4), 86)       # 86.25

    def test_halves_round_up(self):
        self.assertEqual(P.final_grade([85, 86], 2), 86)               # 85.5
        self.assertEqual(P.final_grade([74, 75], 2), 75)               # 74.5 passes

    def test_no_final_grade_until_every_period_has_one(self):
        self.assertIsNone(P.final_grade([85, None, 88], 3))
        self.assertIsNone(P.final_grade([85, 88], 3))
        self.assertIsNone(P.final_grade([], 0))


class PeriodNameTests(SimpleTestCase):
    def test_names_follow_the_year_own_labels(self):
        self.assertEqual(P.name(periods('Q', 4)[1]), 'Quarter 2')
        self.assertEqual(P.name(periods('T', 3)[0]), 'Term 1')
        self.assertEqual(P.name(periods('S', 2)[1]), 'Semester 2')
        self.assertEqual(P.name(None), '')
        self.assertEqual(P.word(periods=periods('T', 3), plural=True), 'Terms')
        self.assertEqual(P.grade_word(periods('T', 3)[0]), 'term')


class ViewTests(SimpleTestCase):
    def setUp(self):
        self.terms = periods('T', 3)

    def test_one_period(self):
        view = P.View('period', self.terms, self.terms[1])
        self.assertEqual((view.key, view.label, view.short, view.phrase), ('2', 'Term 2', 'T2', 'Term 2 grades'))
        self.assertEqual(view.quarters, [self.terms[1]])

    def test_all_periods_reads_its_span(self):
        view = P.View('all', self.terms, span=self.terms[:2])
        self.assertEqual((view.key, view.label, view.short, view.phrase), ('all', 'All terms', 'All', 'grades'))
        self.assertIsNone(view.period)
        self.assertEqual(view.quarters, self.terms[:2])
        self.assertEqual(P.View('all', self.terms).quarters, self.terms)

    def test_final_grades_read_every_period(self):
        view = P.View('final', self.terms, self.terms[0])            # a period given to Final is ignored
        self.assertEqual((view.key, view.label, view.short, view.phrase), ('final', 'Final grades', 'Final', 'final grades'))
        self.assertEqual(view.quarters, self.terms)

    def test_an_unknown_kind_is_one_period(self):
        self.assertEqual(P.View('nonsense', self.terms, self.terms[0]).kind, 'period')

    def test_pick_and_picker(self):
        self.assertEqual(P.pick(self.terms, 'all').kind, 'all')
        self.assertEqual(P.pick(self.terms, 'final').kind, 'final')
        self.assertEqual(P.pick(self.terms, '3').period, self.terms[2])
        self.assertEqual(P.pick(self.terms, 'x', default=self.terms[0]).period, self.terms[0])
        self.assertIsNone(P.pick([], 'all'))
        options = P.picker(self.terms, current=self.terms[1])
        self.assertEqual([o['value'] for o in options], ['all', '1', '2', '3', 'final'])
        self.assertEqual(options[2]['label'], 'Term 2 (current)')


class MergeTests(SimpleTestCase):
    def setUp(self):
        self.terms = periods('T', 3)
        # one learner and subject over three terms, with components; a second subject has only one term
        self.rows = [{'enrollment_id': 1, 'subject_id': 1, 'grade': g, 'ww': ww, 'pt': 80, 'qa': qa}
                     for g, ww, qa in ((80, 70, None), (84, 80, 90), (90, 90, 92))]
        self.rows.append({'enrollment_id': 1, 'subject_id': 2, 'grade': 77, 'ww': None, 'pt': None, 'qa': None})

    def test_one_period_passes_rows_through(self):
        view = P.View('period', self.terms, self.terms[0])
        self.assertEqual(P.merge(self.rows, view), self.rows)
        self.assertEqual(P.merge(self.rows, None), self.rows)

    def test_all_periods_take_the_mean_of_grades_and_components(self):
        merged = {r['subject_id']: r for r in P.merge(self.rows, P.View('all', self.terms))}
        self.assertAlmostEqual(merged[1]['grade'], (80 + 84 + 90) / 3)
        self.assertAlmostEqual(merged[1]['ww'], 80)
        self.assertAlmostEqual(merged[1]['qa'], 91)                 # the term without a score is left out
        self.assertEqual(merged[2]['grade'], 77)
        self.assertIsNone(merged[2]['ww'])

    def test_final_needs_every_period_of_the_class(self):
        merged = P.merge(self.rows, P.View('final', self.terms))
        self.assertEqual([(r['subject_id'], r['grade']) for r in merged], [(1, 85)])     # 84.67 rounds to 85
        # a class graded in one period only (count_of) has its final grade from that period
        merged = P.merge(self.rows, P.View('final', self.terms), count_of=lambda r: 3 if r['subject_id'] == 1 else 1)
        self.assertEqual(sorted((r['subject_id'], r['grade']) for r in merged), [(1, 85), (2, 77)])


class LocalDatabaseOnlyTests(SimpleTestCase):
    def test_local_hosts_are_allowed(self):
        for host in ('localhost', '127.0.0.1', '::1', '', None):
            check_local({'default': {'HOST': host}})

    def test_any_other_host_is_refused(self):
        for host in ('db.abcdefgh.supabase.co', 'aws-0-ap-southeast-1.pooler.supabase.com', '10.0.0.5', 'postgres'):
            with self.assertRaises(ImproperlyConfigured, msg=host):
                check_local({'default': {'HOST': host}})

    def test_every_database_is_checked(self):
        with self.assertRaises(ImproperlyConfigured):
            check_local({'default': {'HOST': 'localhost'}, 'other': {'HOST': 'example.com'}})
