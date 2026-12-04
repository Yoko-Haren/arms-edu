"""Every page of the portals opens for the people it is for: one GET per page for each kind of account, on both demo
schools (four quarters and three terms).

The pages are read from the URL patterns, so a new page is checked without being added here. NOT_200 lists the pages
that answer a plain GET with something else on purpose, and why; an address that only forwards to another page
(RedirectView) is expected to forward. Addresses that act when called (sign out, mark as read, retrain the forecaster,
save) are never fetched.
"""
import re

from django.core.cache import cache
from django.test import TestCase
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from django.views.generic import RedirectView

from academics.models import Section
from demo import fixtures as F
from enrollment.models import Enrollment
from scheduling.models import ClassAssignment

ACTS = re.compile(r'(signout|logout|retrain|read-all|mark-notifications-read|assessments/save/)')

PAGES = {                                         # the addresses each kind of account works in
    'teacher': ('/teachers/', '/assessments/', '/accounts/settings/'),
    'registrar': ('/registrars/', '/accounts/settings/'),
    'head': ('/heads/', '/accounts/settings/'),
    'admin': ('/admin-panel/', '/accounts/settings/'),
}
TEACHERS = ('adviser', 'subject teacher', 'senior high adviser')

NOT_200 = {
    '/teachers/advisory/': (302, 'the old address of My Advisory, which is now the teacher home page'),
    '/teachers/api/learner-advice/': (404, 'asks for a learner (?enrollment=)'),
    '/teachers/class-records/upload/review/': (302, 'nothing uploaded yet: back to the upload page'),
    '/teachers/school-forms/upload/review/': (302, 'nothing uploaded yet: back to the upload page'),
    '/registrars/school-forms/download/': (302, 'asks for a form and a section: back to School Forms'),
    '/registrars/school-forms/report-cards/': (400, 'asks for a section'),
    '/heads/users/create/': (405, 'the Add user form posts here'),
    '/heads/school-year/grading-rules/': (405, 'the grading rules form posts here'),
    '/admin-panel/login/': (302, 'already signed in: on to the portal'),
}
NOT_200_FOR = {
    ('subject teacher', '/teachers/school-forms/upload/'): (302, 'only advisers upload school forms'),
}


def page_routes():
    """[(address, forwards)] of every GET page without a parameter in its address; forwards: a RedirectView."""
    out = []

    def walk(patterns, prefix='', namespace=None):
        for p in patterns:
            if isinstance(p, URLResolver):
                inner = (f'{namespace}:{p.namespace}' if namespace else p.namespace) if p.namespace else namespace
                if (inner or '').startswith('legacy_admin_panel'):       # the old /admin/ addresses of the same pages
                    continue
                walk(p.url_patterns, prefix + str(p.pattern), inner)
            elif isinstance(p, URLPattern) and '<' not in str(p.pattern):
                address = '/' + prefix + str(p.pattern)
                if not ACTS.search(address):
                    out.append((address, getattr(p.callback, 'view_class', None) is RedirectView))
    walk(get_resolver().url_patterns)
    return out


ROUTES = page_routes()


class PortalPagesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.people = {code: F.people(code) for code in F.SCHOOLS}
        cls.admin = F.make_admin()

    def setUp(self):
        cache.clear()                              # sign-in and request limits live in the cache

    def expected(self, kind, address, forwards):
        if (kind, address) in NOT_200_FOR:
            return NOT_200_FOR[(kind, address)][0]
        if address in NOT_200:
            return NOT_200[address][0]
        return 302 if forwards else 200

    def check(self, user, kind, addresses, label):
        self.client.force_login(user)
        for address, forwards in addresses:
            with self.subTest(label, address=address):
                response = self.client.get(address)
                self.assertEqual(response.status_code, self.expected(kind, address, forwards),
                                 f'{label} {address} -> {response.status_code} {response.get("Location", "")}')
        self.client.logout()

    def pages_of(self, portal):
        return [(a, f) for a, f in ROUTES if a.startswith(PAGES[portal])]

    def test_the_lists_name_real_pages(self):
        known = {a for a, _ in ROUTES}
        self.assertFalse(set(NOT_200) - known, 'NOT_200 names an address that is no longer a page')
        self.assertFalse({a for _, a in NOT_200_FOR} - known, 'NOT_200_FOR names an address that is no longer a page')

    def test_each_kind_of_teacher_opens_every_teacher_page(self):
        pages = self.pages_of('teacher')
        self.assertGreater(len(pages), 10)
        self.assertTrue(any('senior high adviser' in people for people in self.people.values()))
        for code, people in self.people.items():
            self.assertTrue({'head', 'registrar', 'adviser', 'subject teacher'} <= set(people), (code, set(people)))
            for kind in TEACHERS:
                if kind in people:
                    self.check(people[kind], kind, pages, f'{code} {kind}')

    def test_the_registrar_opens_every_registrar_page(self):
        for code, people in self.people.items():
            self.check(people['registrar'], 'registrar', self.pages_of('registrar'), f'{code} registrar')

    def test_the_school_head_opens_every_head_page(self):
        for code, people in self.people.items():
            self.check(people['head'], 'head', self.pages_of('head'), f'{code} head')

    def test_the_administrator_opens_every_admin_page(self):
        self.check(self.admin, 'admin', self.pages_of('admin'), 'admin')

    def test_the_period_picker_and_one_learner_class_and_section(self):
        for code, people in self.people.items():
            sy = F.current_year(code)
            first = F.periods(sy)[0]
            section = Section.objects.filter(school_year=sy, is_active=True, adviser=people['adviser']).order_by('id').first()
            learner = Enrollment.objects.filter(section=section, school_year=sy).order_by('id').first()
            mine = ClassAssignment.objects.filter(teacher=people['adviser'], school_year=sy).order_by('id').first()
            by_kind = {
                'adviser': ['/teachers/?period=all', '/teachers/?period=final', f'/teachers/?period={first.id}',
                            '/teachers/learners/print/records/?period=all',
                            reverse('teachers:learner_print', args=[learner.id]) + '?period=all',
                            reverse('teachers:class_ecr', args=[mine.id])] +
                           [reverse('teachers:learner_record', args=[learner.id]) + f'?period={v}'
                            for v in ('all', 'final', first.id)],
                'registrar': [reverse('registrars:section_detail', args=[section.id]),
                              reverse('registrars:learner_detail', args=[learner.id]),
                              reverse('registrars:grade_class_detail', args=[mine.id, first.id])],
                'head': ['/heads/ai-dashboard/?period=all', '/heads/ai-dashboard/?period=final',
                         '/heads/ai-dashboard/learners/?period=all', '/heads/ai-dashboard/learners/?period=final',
                         reverse('heads-school-performance-sy', args=[sy.id]),
                         reverse('heads-learner-record', args=[learner.id]) + '?period=all',
                         reverse('heads-learner-print', args=[learner.id]) + '?period=all'],
            }
            for kind, addresses in by_kind.items():
                self.check(people[kind], kind, [(a, False) for a in addresses], f'{code} {kind}')
            head = people['head']
            self.check(self.admin, 'admin', [(reverse('admin_panel:school_detail', args=[head.profile.school_id]), False),
                                             (reverse('admin_panel:principal_detail', args=[head.id]), False)], 'admin')

    def test_a_portal_turns_away_the_other_kinds_of_account(self):
        homes = {'teacher': '/teachers/', 'registrar': '/registrars/', 'head': '/heads/ai-dashboard/', 'admin': '/admin-panel/'}
        people = self.people[F.QUARTERLY]
        users = {'teacher': people['adviser'], 'registrar': people['registrar'], 'head': people['head']}
        for kind, user in users.items():
            self.client.force_login(user)
            for portal, address in homes.items():
                if portal != kind:
                    with self.subTest(kind, portal=portal):
                        self.assertNotEqual(self.client.get(address).status_code, 200)
            self.client.logout()

    def test_signed_out_visitors_are_sent_to_sign_in(self):
        for address in ('/teachers/', '/registrars/', '/heads/ai-dashboard/', '/admin-panel/'):
            with self.subTest(address=address):
                response = self.client.get(address)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response['Location'].startswith(reverse('signin')), response['Location'])

    def test_the_public_pages_open_for_everyone(self):
        for address in ('/', reverse('signin'), '/accounts/password-reset/'):
            with self.subTest(address=address):
                self.assertEqual(self.client.get(address).status_code, 200)
