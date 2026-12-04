"""Learner tables and one learner's record (analytics/learners.py, objective 2), on the demo schools' saved grades.

For every view of the Period picker (each period, All, Final) and every school year of both demo schools: the table
shows each learner's grade in each subject as worked out here straight from the saved grades, and the record of a
learner agrees with their row (grades, average, subjects below the passing mark) and has one recommendation for each
subject with a grade, at the stage its performance level calls for.
"""
from statistics import fmean

from django.test import TestCase

from academics.models import SchoolYear, Section
from analytics import learners as L
from core import grading_policy as policy
from core import periods as P
from demo import fixtures as F
from enrollment.models import Enrollment
from grades.models import GradeComponent

LEARNERS_PER_SECTION = 8          # records opened per section and view


def views(periods):
    return [P.View('period', periods, p) for p in periods] + [P.View('all', periods), P.View('final', periods)]


def expected(section, sy, periods, assignments, view):
    """{(enrollment id, subject code): grade} as the view shows it, from the saved grades."""
    classes = {a.subject_id: a for a in assignments}
    saved = {}
    for e, subject_id, period_id, grade in GradeComponent.objects.filter(
            P.HAS_GRADE, enrollment__section=section, enrollment__school_year=sy, enrollment__status__in=L.ACTIVE,
            subject_id__in=classes).values_list('enrollment_id', 'subject_id', 'quarter_id', P.GRADE):
        saved.setdefault((e, subject_id), {})[period_id] = float(grade)
    out = {}
    for (e, subject_id), grades in saved.items():
        mine = P.for_class(classes[subject_id], periods)
        if view.period:
            grade = grades.get(view.period.id) if view.period in mine else None
        elif view.kind == 'all':
            present = [grades[p.id] for p in view.quarters if p.id in grades]
            grade = fmean(present) if present else None
        else:
            grade = P.final_grade([grades.get(p.id) for p in mine], len(mine))
        if grade is not None:
            out[(e, classes[subject_id].subject.subject_code)] = grade
    return out


class LearnerTableTests(TestCase):
    def setUp(self):
        self.addCleanup(policy.activate, None)            # back to the default DepEd order after each test

    def assertClose(self, got, want, msg=None):
        self.assertEqual(set(got), set(want), msg)
        for key in want:
            self.assertAlmostEqual(got[key], want[key], delta=0.051, msg=f'{msg} {key}')

    def check_school(self, code):
        school = F.school(code)
        policy.activate(school)
        shown = {'period': 0, 'all': 0, 'final': 0}
        for sy in SchoolYear.objects.filter(school=school).order_by('date_start'):
            periods = F.periods(sy)
            section = (Section.objects.filter(school_year=sy, is_active=True, grade_level__grade_number__range=(7, 10))
                       .select_related('grade_level').order_by('id').first())
            if section is None or not periods:
                continue
            assignments = L.section_assignments(section, sy)
            # the year as it is, and the year as if it ended after its graded periods: the demo's current year has
            # grades in its first periods only, so that is where a Final grade can be worked out
            graded = [p for p in periods if GradeComponent.objects.filter(P.HAS_GRADE, enrollment__section=section, quarter=p).exists()]
            for span in ([periods, graded] if graded and graded != periods else [periods]):
                for view in views(span):
                    label = f'{code} {sy.year_label} {section.section_name} {view.label} of {len(span)}'
                    want = expected(section, sy, span, assignments, view)
                    shown[view.kind] += bool(want)
                    table = L.table(sy, span, view, [(section, assignments)])
                    codes = [c['code'] for c in table['columns']]
                    got = {(row['id'], c): g for row in table['rows'] for c, g in zip(codes, row['grades']) if g is not None}
                    self.assertClose(got, {k: round(g, 1) for k, g in want.items()}, label)
                    rows = {row['id']: row for row in table['rows']}
                    self.assertEqual(len(rows), Enrollment.objects.filter(section=section, school_year=sy, status__in=L.ACTIVE).count())
                    for enrollment in Enrollment.objects.filter(id__in=list(rows)[:LEARNERS_PER_SECTION]).select_related(
                            'student', 'section', 'section__grade_level'):
                        self.check_record(enrollment, sy, span, view, assignments, rows[enrollment.id], codes, label)
        self.assertTrue(all(shown.values()), f'{code}: some view never showed a grade {shown}')

    def check_record(self, enrollment, sy, periods, view, assignments, row, codes, label):
        record = L.record(enrollment, sy, periods, view, assignments, reader='teacher', register=False)
        label = f'{label} {record["name"]}'
        mine = {r['code']: r['grade'] for r in record['rows'] if r['grade'] is not None}
        self.assertClose(mine, {c: g for c, g in zip(codes, row['grades']) if g is not None}, label)
        self.assertEqual(record['subjects'], len(mine), label)
        if row['average'] is None:
            self.assertIsNone(record['average'], label)
        else:
            self.assertAlmostEqual(record['average'], row['average'], delta=0.051, msg=label)
        self.assertEqual(record['below'], row['below'], label)
        finals = [h['final'] for h in record['heads']]
        if view.period:
            self.assertEqual(finals, [False], label)
        elif view.kind == 'all':
            self.assertEqual(finals, [False] * len(periods) + [True], label)
        else:
            self.assertEqual(finals, [True], label)
        self.assertEqual(sorted(r['code'] for r in record['recs']), sorted(mine), label)
        for rec in record['recs']:
            self.assertEqual(rec['stage'] == 'remediate', not policy.level_of(rec['grade'])['passing'], f'{label} {rec["code"]}')

    def test_quarterly_school(self):
        self.check_school(F.QUARTERLY)

    def test_three_term_school(self):
        self.check_school(F.TERMS)
