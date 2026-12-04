"""Transmutation under both DepEd orders and a learner's grade from raw scores, as the e-class records compute them
(grades/ecr.py). No database needed."""
from decimal import Decimal as D

from django.test import SimpleTestCase

from core import grading_policy as GP
from grades import ecr

LANGUAGES = ecr.AREA_WEIGHTS['languages'][1]          # written work 30%, performance tasks 50%, quarterly assessment 20%


class Do8TransmutationTests(SimpleTestCase):
    """DepEd Order No. 8, s. 2015: VLOOKUP(initial grade, table, TRUE), each band's lowest initial grade included."""

    def test_band_edges(self):
        cases = {'100': 100, '98.4': 99, '98.39': 98, '84': 90, '83.99': 89, '60': 75, '59.99': 74, '4': 61,
                 '3.99': 60, '0': 60}
        self.assertEqual({k: ecr.transmute(D(k)) for k in cases}, cases)

    def test_no_initial_grade_has_no_grade(self):
        self.assertIsNone(ecr.transmute(None))

    def test_every_band_is_one_point_higher_than_the_last(self):
        grades = [g for _, g in ecr.TRANSMUTATION]
        self.assertEqual(grades, list(range(60, 101)))
        self.assertEqual(ecr.transmute(D('59.9999')), 74)            # 60 is the passing band's lowest initial grade


class Do15TermTransmutationTests(SimpleTestCase):
    """DepEd Order No. 015, s. 2026: the three-term record's own lookup, MATCH(IG, minimums, -1) + 1. An initial grade
    exactly on a band's minimum lands one band lower, and 0 gives no grade: ARMS keeps the record's arithmetic."""

    def test_band_edges_as_the_record_computes_them(self):
        cases = {'100': 100, '99.5': 100, '99.49': 99, '83.5': 86, '75.91': 80, '75.9': 79, '70.01': 75, '70': 74,
                 '0.01': 60}
        self.assertEqual({k: ecr.term_transmute(D(k)) for k in cases}, cases)

    def test_zero_and_none_have_no_grade(self):
        self.assertIsNone(ecr.term_transmute(D(0)))
        self.assertIsNone(ecr.term_transmute(None))

    def test_the_table_covers_60_to_100(self):
        self.assertEqual(sorted(g for _, g in ecr.TERM_TRANSMUTATION), list(range(60, 101)))


class OrderOfTheSchoolTests(SimpleTestCase):
    def test_each_order_has_its_own_table(self):
        self.assertIs(ecr.transmuter(GP.DO15_2026), ecr.term_transmute)
        self.assertIs(ecr.transmuter(GP.DO8_2015), ecr.transmute)
        self.assertIs(ecr.transmuter(None), ecr.transmute)

    def test_the_record_kind_names_its_order(self):
        self.assertEqual(ecr.record_policy('TERM'), GP.DO15_2026)
        self.assertEqual(ecr.record_policy('QUARTER'), GP.DO8_2015)
        self.assertEqual(ecr.record_policy('SSHS'), GP.DO8_2015)

    def test_the_same_initial_grade_under_each_order(self):
        self.assertEqual(ecr.transmute(D('70')), 81)
        self.assertEqual(ecr.term_transmute(D('70')), 74)


def scores(ww, pt, qa, hps_ww=(10, 10), hps_pt=(50,), hps_qa=(50,)):
    as_dec = lambda xs: [None if x is None else D(str(x)) for x in xs]
    return {'ww': as_dec(ww), 'pt': as_dec(pt), 'qa': as_dec(qa),
            'hps': {'ww': as_dec(hps_ww), 'pt': as_dec(hps_pt), 'qa': as_dec(hps_qa)}}


class ComputeTests(SimpleTestCase):
    """One learner's quarterly grade from raw scores, cell by cell as the four-quarter record computes it."""

    def test_a_full_set_of_scores(self):
        out = ecr.compute(scores([8, 9], [40], [45]), LANGUAGES)
        self.assertEqual([out[p]['ps'] for p in ('ww', 'pt', 'qa')], [D('85.00'), D('80.00'), D('90.00')])
        self.assertEqual([out[p]['ws'] for p in ('ww', 'pt', 'qa')], [D('25.50'), D('40.00'), D('18.00')])
        self.assertEqual(out['initial'], D('83.50'))
        self.assertEqual(out['quarterly'], 89)
        self.assertEqual(out['missing'], [])

    def test_the_school_order_picks_the_table(self):
        out = ecr.compute(scores([8, 9], [40], [45]), LANGUAGES, table=ecr.term_transmute)
        self.assertEqual((out['initial'], out['quarterly']), (D('83.50'), 86))

    def test_percentages_round_half_up_to_two_places(self):
        out = ecr.compute(scores([2], [40], [45], hps_ww=(3,)), LANGUAGES)
        self.assertEqual(out['ww']['ps'], D('66.67'))

    def test_no_quarterly_assessment_yet_means_no_grade(self):
        out = ecr.compute(scores([8, 9], [40], [None]), LANGUAGES)
        self.assertEqual((out['initial'], out['quarterly'], out['missing']), (None, None, ['qa']))

    def test_a_blank_component_counts_zero_once_there_is_an_assessment(self):
        out = ecr.compute(scores([8, 9], [None], [45]), LANGUAGES)
        self.assertEqual((out['initial'], out['quarterly']), (D('43.50'), 70))

    def test_senior_high_needs_every_weighted_component(self):
        out = ecr.compute(scores([8, 9], [None], [45]), LANGUAGES, every_part=True)
        self.assertEqual((out['initial'], out['quarterly'], out['missing']), (None, None, ['pt']))
        # a component without weight (Work Immersion's quarterly assessment) is not needed
        out = ecr.compute(scores([8, 9], [40], [None]), (D('0.5'), D('0.5'), D('0')), every_part=True)
        self.assertEqual(out['missing'], [])
        self.assertEqual(out['initial'], D('82.50'))

    def test_descriptors(self):
        self.assertEqual([ecr.descriptor(g) for g in (95, 88, 80, 75, 74)], [
            'Outstanding', 'Very_Satisfactory', 'Satisfactory', 'Fairly_Satisfactory', 'Did_Not_Meet_Expectations'])
