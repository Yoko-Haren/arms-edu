"""What the tests take from the two demo schools the test runner builds (core/testing.py): each school, its current
school year and periods, and one person for each kind of account."""
from django.contrib.auth import get_user_model

from academics.models import Quarter, School, SchoolYear, Section
from accounts.models import UserProfile
from scheduling.models import ClassAssignment

QUARTERLY, TERMS = 'DEMO-ARMS', 'DEMO-TERM'          # four quarters (DO 8, s. 2015); three terms (DO 015, s. 2026)
SCHOOLS = (QUARTERLY, TERMS)


def school(code):
    return School.objects.get(school_id=code)


def current_year(code):
    return SchoolYear.objects.get(school__school_id=code, is_current=True)


def periods(sy):
    return list(Quarter.objects.filter(school_year=sy).order_by('quarter_number'))


def people(code):
    """{kind: user} for the school: 'head', 'registrar', 'adviser' (Junior High), 'subject teacher' (no advisory) and
    'senior high adviser' where the school has Senior High."""
    sy = current_year(code)
    staff = UserProfile.objects.filter(school__school_id=code, is_active=True, user__is_active=True).order_by('user_id')
    teachers = staff.filter(role='teacher')
    advising = Section.objects.filter(school_year=sy, is_active=True, adviser__isnull=False)
    found = {
        'head': staff.filter(role='schoolhead').first(),
        'registrar': staff.filter(role='registrar').first(),
        'adviser': teachers.filter(user__in=advising.filter(grade_level__grade_number__range=(7, 10)).values('adviser')).first(),
        'subject teacher': teachers.filter(user__in=ClassAssignment.objects.filter(school_year=sy).values('teacher'))
                                  .exclude(user__in=advising.values('adviser')).first(),
        'senior high adviser': teachers.filter(user__in=advising.filter(grade_level__grade_number__gte=11).values('adviser')).first(),
    }
    return {kind: profile.user for kind, profile in found.items() if profile is not None}


def make_admin():
    """A System Administrator for the test database (the demo seed makes none)."""
    user = get_user_model().objects.create_user('test-admin', email='test-admin@example.test', is_staff=True, is_superuser=True)
    user.profile.role = 'admin'                 # through user.profile: saving the user saves it (accounts/models.py)
    user.save()
    return user
