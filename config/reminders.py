"""Time-based notifications, sent once a day by Vercel Cron (vercel.json "crons" calls /cron/reminders/).

For every school whose current grading period has a deadline coming up (three days or less) or just passed:
- each teacher with classes not yet submitted gets "Term 2 grades are due in 2 days" in their bell;
- each registrar with submitted classes still to validate gets the same about the validation deadline.
A person gets one such reminder a day at most (communication.notify.sent_recently). The run is written to the audit
trail with how many reminders went out.

Vercel calls the endpoint with "Authorization: Bearer <CRON_SECRET>"; any other caller is refused. It lives in config
because it joins the teacher and registrar portals' class states with communication and audit
(scripts/check_layers.py).
"""
import hmac
from collections import defaultdict

from django.conf import settings
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET

from academics.models import Quarter, School, SchoolYear
from audit import trail
from communication.notify import notify, sent_recently
from core import periods as P
from scheduling.models import ClassAssignment
from teachers import records as R

SOON = 3                                         # days before a deadline when the reminders start
WAITING_ON_TEACHER = ('not_started', 'encoding', 'ready', 'returned')
TYPE = 'GRADE_DEADLINE_REMINDER'


def _due(days):
    if days > 1:
        return f'are due in {days} days'
    if days == 1:
        return 'are due tomorrow'
    if days == 0:
        return 'are due today'
    return 'were due yesterday' if days == -1 else f'were due {-days} days ago'


def _in_window(days):
    return days is not None and -1 <= days <= SOON


def send_deadline_reminders():
    """Send the day's deadline reminders. Returns {'teachers': n, 'registrars': n, 'schools': n}."""
    sent = {'teachers': 0, 'registrars': 0, 'schools': 0}
    for school in School.objects.filter(is_active=True):
        sy = SchoolYear.objects.filter(school=school, is_current=True).first()
        periods = list(Quarter.objects.filter(school_year=sy).order_by('quarter_number')) if sy else []
        current = P.current(periods)
        if current is None or current.is_grades_locked:
            continue
        enc_days, _ = P.deadline_info(current)
        val_days, _ = P.deadline_info(current, field='grade_validation_deadline')
        if not (_in_window(enc_days) or _in_window(val_days)):
            continue
        assignments = [a for a in ClassAssignment.objects.filter(school_year=sy, section__school=school, is_active=True,
                                                                 teacher__is_active=True)
                       .select_related('section', 'section__grade_level', 'subject', 'teacher', 'semester')
                       if current in P.for_class(a, periods)]
        rows = R.overview(assignments, periods, current)
        word = P.name(current)
        sent['schools'] += 1

        if _in_window(enc_days):                 # teachers: classes not submitted yet
            pending = defaultdict(list)
            for row in rows:
                if row['state'] in WAITING_ON_TEACHER:
                    a = row['assignment']
                    pending[a.teacher].append(f'{a.subject.subject_code} {a.section.section_name}')
            title = f'Deadline: {word} grades {_due(enc_days)}'
            for teacher, classes in pending.items():
                if sent_recently(teacher, TYPE, None, 'Deadline:', hours=20):
                    continue
                listed = ', '.join(classes[:4]) + (f' and {len(classes) - 4} more' if len(classes) > 4 else '')
                sent['teachers'] += notify([teacher], TYPE, title,
                                           f'{len(classes)} class{"es" if len(classes) != 1 else ""} not submitted yet: {listed}.'
                                           f'{P.due_text(current)}', action_url=reverse('teachers:class_record_list'))

        if _in_window(val_days):                 # registrars: submitted classes to validate
            waiting = sum(1 for row in rows if row['state'] == 'submitted')
            if waiting:
                from django.contrib.auth.models import User
                registrars = User.objects.filter(profile__school=school, profile__role='registrar', is_active=True,
                                                 profile__is_active=True)
                title = f'Deadline: {word} validation {_due(val_days).replace("are", "is").replace("were", "was")}'
                for registrar in registrars:
                    if sent_recently(registrar, TYPE, None, 'Deadline:', hours=20):
                        continue
                    sent['registrars'] += notify([registrar], TYPE, title,
                                                 f'{waiting} submitted class{"es" if waiting != 1 else ""} still to validate.'
                                                 f'{P.due_text(current, field="grade_validation_deadline")}',
                                                 action_url=f"{reverse('registrars:grade_validation')}?period={current.id}")
    return sent


def _authorized(request):
    secret = settings.CRON_SECRET
    given = request.headers.get('Authorization', '')
    return bool(secret) and hmac.compare_digest(given, f'Bearer {secret}')


@require_GET
def cron_reminders(request):
    if not _authorized(request):
        return JsonResponse({'error': 'Not allowed'}, status=403)
    sent = send_deadline_reminders()
    total = sent['teachers'] + sent['registrars']
    trail.write([{
        'user_id': None, 'user_name': 'ARMS scheduler', 'user_role': 'system', 'action_type': 'SEND_REMINDERS',
        'resource_type': 'Notification', 'resource_id': '', 'affected_student_id': None,
        'details': {'description': f'Daily deadline reminders: {sent["teachers"]} to teachers, {sent["registrars"]} to '
                                   f'registrars, in {sent["schools"]} school{"s" if sent["schools"] != 1 else ""}',
                    'status': 'Sent' if total else 'Nothing due', 'run_at': timezone.now().isoformat()},
        'ip_address': '0.0.0.0', 'user_agent': request.META.get('HTTP_USER_AGENT', '')[:500],
    }])
    return JsonResponse({'ok': True, **sent})
