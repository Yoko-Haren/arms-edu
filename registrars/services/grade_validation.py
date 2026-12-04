"""Grade validation and the period lock.

A class reaches the registrar when its teacher submits it with every learner graded. The registrar validates it once
the automatic checks (grades.review) pass, or returns it with a note; the teacher and the School Head are told either
way. Locking a period makes its validated grades final.
"""
from django.urls import reverse
from django.utils import timezone

from academics.models import Quarter
from communication.notify import notify, notify_school_heads, sent_recently, subject_view_url
from core import grading_policy
from core import periods as P
from grades.models import GradeComponent
from grades.review import review_classes
from scheduling.models import ClassAssignment

from . import ACTIVE_ENROLLMENT


GRADE_STATES = {          # label, pill tone, what it means
    'not_started': ('Not started', 'muted', 'No grades yet.'),
    'encoding': ('Teacher encoding', 'warn', 'Some learners still have no grade.'),
    'ready': ('Not submitted', 'warn', 'Every learner has a grade, but the teacher has not submitted them yet.'),
    'submitted': ('Ready to validate', 'info', 'The teacher submitted every grade.'),
    'returned': ('Returned', 'risk', 'Sent back to the teacher for correction.'),
    'validated': ('Validated', 'good', 'Validated. The teacher can no longer change these grades.'),
    'locked': ('Finalized', 'good', 'The period is locked, so these grades are final.'),
}


STATE_FILTERS = (('submitted', 'Ready to validate'), ('ready', 'Not submitted'), ('encoding', 'Teacher encoding'),
                 ('returned', 'Returned'), ('not_started', 'Not started'), ('validated', 'Validated'), ('locked', 'Finalized'))


WAITING_ON_TEACHER = ('not_started', 'encoding', 'ready')


def class_name(a):
    return f'{a.section.grade_level.grade_name} {a.section.section_name} · {a.subject.subject_code}'


def class_grades(assignment, period):
    """The class's grades in a period, for its enrolled learners (grades of learners who left are not acted on)."""
    return GradeComponent.objects.filter(quarter=period, subject=assignment.subject, enrollment__section=assignment.section,
                                         enrollment__status__in=ACTIVE_ENROLLMENT)


def teacher_class_url(assignment):
    return f"{reverse('teachers:class_record_list')}#class-{assignment.id}"


def overview(school, current_sy, period, periods):
    """Every active class graded in the period (a Senior High class only in its semester), with its state and checks."""
    assignments = [a for a in ClassAssignment.objects.filter(school_year=current_sy, section__school=school, is_active=True)
                   .select_related('section', 'section__grade_level', 'subject', 'subject__subject_family', 'teacher', 'semester')
                   .order_by('section__grade_level__sort_order', 'section__section_name', 'subject__subject_code')
                   if period in P.for_class(a, periods)]
    reviews = review_classes(assignments, period, school.passing_grade, grading_policy.key_of(school))
    rows = []
    for a in assignments:
        review = reviews[a.id]
        label, tone, hint = GRADE_STATES[review['state']]
        rows.append({
            'assignment': a, 'review': review, 'state': review['state'], 'label': label, 'tone': tone, 'hint': hint,
            'enrolled': review['enrolled'], 'encoded': review['graded'],
            'percent': min(round(review['graded'] * 100 / review['enrolled']), 100) if review['enrolled'] else 0,
            'clean': review['can_validate'] and not review['warnings'],
        })
    return rows


def plural(n, many='es', one=''):
    return one if n == 1 else many


def who(user):
    return user.get_full_name() or user.username


def validate(assignment, period, by, tell_heads=True):
    """Validate the class's submitted grades; tell the teacher (and the School Head). by: the registrar. Returns how
    many grades were validated."""
    count = class_grades(assignment, period).filter(validation_status='Submitted').update(
        validation_status='Validated', validated_by=by, validation_date=timezone.now(), validation_notes='')
    where = class_name(assignment)
    notify([assignment.teacher], 'GRADE_VALIDATED', f'Validated: {where}',
           f'{who(by)} validated your {P.name(period)} grades for {count} learner{plural(count, "s")}.',
           teacher_class_url(assignment), priority='Low', assignment_id=assignment.id)
    if tell_heads:
        notify_school_heads(assignment.section.school, 'GRADE_VALIDATED', f'Grades validated: {where}',
                            f'{who(by)} validated {P.name(period)} grades for {count} learners.',
                            subject_view_url(assignment.subject_id, period), priority='Low')
    return count


def reminder_text(review, period):
    due = P.due_text(period)
    word = P.name(period)
    return {
        'not_started': f'No {word} grades yet for this class.{due}',
        'encoding': f'{review["missing"]} of {review["enrolled"]} learners still have no {word} grade.{due}',
        'ready': f'Every learner has a {word} grade. Please submit them for validation.{due}',
    }.get(review['state'])


def why_not(review):
    if review['state'] == 'submitted':
        return 'These grades did not pass every check. Return them to the teacher with a note on what to correct.'
    return {
        'ready': 'The teacher has not submitted these grades yet. You can send a reminder.',
        'encoding': 'Not every learner has a grade yet.',
        'not_started': 'There are no grades to validate yet.',
        'returned': 'These grades are back with the teacher for correction.',
        'validated': 'These grades are already validated.',
    }.get(review['state'], 'These grades cannot be validated now.')


def lock(school, current_sy, period, by):
    """Lock the period: its validated grades become final, no teacher can change its grades, the next period that is
    not locked becomes current, the School Heads are told and the grade forecaster retrains. Returns that next period."""
    word = P.name(period)
    period_grades = GradeComponent.objects.filter(quarter=period, enrollment__section__school=school)
    now = timezone.now()
    period.is_grades_locked, period.locked_by, period.locked_at = True, by, now
    period.save()
    following = P.current(Quarter.objects.filter(school_year=current_sy).order_by('quarter_number'))
    P.mark_current(following)
    period_grades.filter(validation_status='Validated').update(validation_status='Finalized')
    period_grades.update(is_locked=True, locked_by=by, locked_at=now)
    notify_school_heads(school, 'GRADE_VALIDATED', f'{word} grades are locked',
                        f'{who(by)} locked {word}, SY {current_sy.year_label}. The grades are final.',
                        reverse('heads-ai-dashboard'))
    # final grades are what the grade forecaster learns from: retrain it in the background
    from ml_engine import training
    training.start(f'{school.short_name or school.school_name}: {word}, SY {current_sy.year_label} locked', by=who(by))
    return following


def unlock(school, period, by):
    """Unlock the period so grades can be corrected; it becomes the current period again and the School Heads are told."""
    word = P.name(period)
    period_grades = GradeComponent.objects.filter(quarter=period, enrollment__section__school=school)
    period.is_grades_locked, period.locked_by, period.locked_at = False, None, None
    period.save()
    P.mark_current(period)
    period_grades.update(is_locked=False, locked_by=None, locked_at=None)
    period_grades.filter(validation_status='Finalized').update(validation_status='Validated')
    notify_school_heads(school, 'GRADE_RETURNED', f'{word} grades were unlocked',
                        f'{who(by)} unlocked {word} so grades can be corrected.',
                        reverse('heads-ai-dashboard'))


def ready_to_validate(school, current_sy, period, periods):
    """(classes, held): the submitted classes that passed every check, and how many submitted classes have checks to
    look at first. Validate All validates the first one by one (validate) and then tells the School Heads once."""
    rows = overview(school, current_sy, period, periods)
    done = [r['assignment'] for r in rows if r['state'] == 'submitted' and r['clean']]
    held = sum(1 for r in rows if r['state'] == 'submitted' and not r['clean'])
    return done, held


def tell_heads_validated(school, period, count, by):
    """Tell the School Heads that Validate All validated count classes of the period."""
    word = P.name(period)
    notify_school_heads(school, 'GRADE_VALIDATED', f'{word}: {count} class{plural(count)} validated',
                        f'{who(by)} validated {count} submitted class{plural(count)} '
                        f'that passed every check for {word}.', reverse('heads-ai-dashboard'), priority='Low')


def remind_all(school, current_sy, period, periods):
    """Remind each teacher whose classes still wait for their grades, unless they got a reminder in the last 12 hours.
    (sent, skipped): how many teachers got one and how many were left out."""
    word = P.name(period)
    by_teacher = {}
    for r in overview(school, current_sy, period, periods):
        if r['state'] in WAITING_ON_TEACHER and r['assignment'].teacher_id:
            by_teacher.setdefault(r['assignment'].teacher, []).append(r)
    sent = 0
    for teacher, rows in by_teacher.items():
        if sent_recently(teacher, 'GRADE_DEADLINE_REMINDER', None, 'Reminder:'):
            continue
        names = ', '.join(class_name(r['assignment']) for r in rows[:4]) + (f' and {len(rows) - 4} more' if len(rows) > 4 else '')
        notify([teacher], 'GRADE_DEADLINE_REMINDER',
               f'Reminder: {len(rows)} class{plural(len(rows))} to submit for {word}',
               f'Please complete and submit the {word} grades of {names}.{P.due_text(period)}',
               reverse('teachers:class_record_list'), priority='High' if P.deadline_info(period)[1] else 'Normal')
        sent += 1
    return sent, len(by_teacher) - sent


def return_grades(school, assignment, period, review, note, by):
    """Send the class's grades back to the teacher with the registrar's note; tell the teacher and the School Heads.
    Returns how many grades went back."""
    where, word = class_name(assignment), P.name(period)
    count = class_grades(assignment, period).exclude(validation_status='Finalized').update(
        validation_status='Returned', validated_by=by, validation_date=timezone.now(), validation_notes=note)
    notify([assignment.teacher], 'GRADE_RETURNED', f'Returned: {where}',
           f'{who(by)} returned your {word} grades for correction: {note}',
           teacher_class_url(assignment), priority='High', assignment_id=assignment.id)
    notify_school_heads(school, 'GRADE_RETURNED', f'Grades returned: {where}',
                        f'{who(by)} returned {word} grades to '
                        f'{review["teacher"] or "the teacher"} for correction: {note}',
                        subject_view_url(assignment.subject_id, period))
    return count


def reminded_recently(assignment):
    """Whether the class's teacher got a reminder about it in the last 12 hours."""
    return sent_recently(assignment.teacher, 'GRADE_DEADLINE_REMINDER', assignment.id, 'Reminder:')


def remind(assignment, period, text):
    """Remind the class's teacher about its grades."""
    notify([assignment.teacher], 'GRADE_DEADLINE_REMINDER', f'Reminder: {class_name(assignment)}', text,
           teacher_class_url(assignment), priority='High' if P.deadline_info(period)[1] else 'Normal',
           assignment_id=assignment.id)


def summary(rows, period, periods):
    """The Grade Validation page's numbers for the period's rows: by state, the filters, the sections, the deadlines."""
    counts = {}
    for row in rows:
        counts[row['state']] = counts.get(row['state'], 0) + 1
    filters = [{'key': key, 'label': label, 'count': counts.get(key, 0)} for key, label in STATE_FILTERS if counts.get(key)]
    section_choices = {}
    for row in rows:                        # the section filter: each section once, in the order of the list
        s = row['assignment'].section
        section_choices.setdefault(s.id, f'{s.grade_level.grade_name} {s.section_name}')
    encode_days, encode_overdue = P.deadline_info(period) if period else (None, False)
    validate_days, validate_overdue = P.deadline_info(period, field='grade_validation_deadline') if period else (None, False)
    return {
        'periods': [{'period': p, 'name': P.name(p), 'current': p == P.current(periods)} for p in periods],
        'period': period,
        'period_name': P.name(period),
        'rows': rows,
        'counts': counts,
        'filters': filters,
        'section_choices': list(section_choices.items()),
        'clean_count': sum(1 for r in rows if r['state'] == 'submitted' and r['clean']),
        'held_count': sum(1 for r in rows if r['state'] == 'submitted' and not r['clean']),
        'waiting_count': sum(1 for r in rows if r['state'] in WAITING_ON_TEACHER),
        'waiting_teachers': len({r['assignment'].teacher_id for r in rows if r['state'] in WAITING_ON_TEACHER and r['assignment'].teacher_id}),
        'pending_count': len(rows) - counts.get('validated', 0) - counts.get('locked', 0),
        'done_count': counts.get('validated', 0) + counts.get('locked', 0),
        'encode_days': encode_days, 'encode_overdue': encode_overdue,
        'validate_days': validate_days, 'validate_overdue': validate_overdue,
    }


def bell_reminders(school, current_sy, current, periods):
    """What needs the registrar in the current period, for the bell: classes to validate, classes past the encoding
    deadline, and a nudge to lock once every class is validated."""
    reminders = []
    if current and not current.is_grades_locked:
        word = P.name(current)
        rows = overview(school, current_sy, current, periods)
        url = f"{reverse('registrars:grade_validation')}?period={current.id}"
        submitted = [r for r in rows if r['state'] == 'submitted']
        if submitted:
            clean = sum(1 for r in submitted if r['clean'])
            days, overdue = P.deadline_info(current, field='grade_validation_deadline')
            detail = f'{clean} passed every check' + (f', {len(submitted) - clean} need a closer look' if clean < len(submitted) else '')
            reminders.append({'icon': 'fi-rr-shield-check', 'url': f'{url}&show=submitted',
                              'title': f'{len(submitted)} class{plural(len(submitted))} ready to validate',
                              'message': f'{detail}.{P.due_text(current, field="grade_validation_deadline")}',
                              'urgent': overdue or (days is not None and days <= 3)})
        waiting = [r for r in rows if r['state'] in WAITING_ON_TEACHER]
        if waiting and P.deadline_info(current)[1]:
            reminders.append({'icon': 'fi-rr-time-quarter-past', 'url': url,
                              'title': f'{len(waiting)} class{plural(len(waiting))} not submitted',
                              'message': f'The {word} encoding deadline has passed. You can remind their teachers from Grade Validation.'})
        if rows and all(r['state'] == 'validated' for r in rows):
            reminders.append({'icon': 'fi-rr-lock', 'url': url, 'title': 'Every class is validated',
                              'message': f'Lock {word} to make its grades final.'})
    return reminders
