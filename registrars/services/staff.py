"""Teacher accounts and teaching loads: the registrar creates teachers one at a time or from a teacher list, resets
their passwords, turns accounts on and off, and gives classes to teachers."""

from django.contrib.auth.models import Group, User
from django.db import transaction

from accounts.models import UserProfile
from accounts.services import temporary_passwords
from accounts.teacher_accounts import TeacherAccountForm
from scheduling.models import ClassAssignment, ClassSchedule


def teacher_options(school, current_sy):
    """Active teachers of the school with their weekly load, lightest first.

    Load uses the class schedule when one exists, otherwise the assignment's
    meetings per week x minutes per meeting.
    """
    teachers = list(
        UserProfile.objects.filter(role='teacher', school=school, is_active=True, user__is_active=True)
        .select_related('user')
    )
    load = {t.user_id: {'classes': 0, 'minutes': 0} for t in teachers}
    if current_sy:
        scheduled_minutes = {}
        for row in ClassSchedule.objects.filter(
            class_assignment__school_year=current_sy, class_assignment__section__school=school,
            class_assignment__is_active=True, is_active=True,
        ).values('class_assignment_id', 'duration_minutes'):
            scheduled_minutes[row['class_assignment_id']] = (
                scheduled_minutes.get(row['class_assignment_id'], 0) + (row['duration_minutes'] or 0)
            )
        for a in ClassAssignment.objects.filter(school_year=current_sy, section__school=school, is_active=True):
            if a.teacher_id not in load:
                continue
            load[a.teacher_id]['classes'] += 1
            load[a.teacher_id]['minutes'] += scheduled_minutes.get(a.id) or (a.minutes_per_meeting * a.meetings_per_week)

    options = []
    for t in teachers:
        info = load[t.user_id]
        hours = round(info['minutes'] / 60, 1)
        options.append({
            'user_id': t.user_id,
            'name': t.full_name,
            'classes': info['classes'],
            'hours': int(hours) if hours == int(hours) else hours,
            'minutes': info['minutes'],
        })
    options.sort(key=lambda o: (o['minutes'], o['classes'], o['name'].lower()))
    for i, option in enumerate(options):
        option['most_available'] = i == 0 and len(options) > 1
    return options


def school_teacher_user(school, user_id):
    """An active teacher account of this school, by auth user id."""
    if not str(user_id).isdigit():
        return None
    profile = UserProfile.objects.filter(
        user_id=user_id, role='teacher', school=school, is_active=True, user__is_active=True
    ).select_related('user').first()
    return profile.user if profile else None


def assign_class(section, subject, teacher, current_sy, created_by=None):
    """Give a class (section + subject) to a teacher; whoever had it before is released."""
    with transaction.atomic():
        ClassAssignment.objects.filter(
            section=section, subject=subject, school_year=current_sy, is_active=True
        ).exclude(teacher=teacher).update(is_active=False)
        assignment = ClassAssignment.objects.filter(
            teacher=teacher, section=section, subject=subject, school_year=current_sy
        ).first()
        if not assignment:
            assignment = ClassAssignment.objects.create(
                teacher=teacher, section=section, subject=subject, school_year=current_sy,
                is_active=True, created_by=created_by,
            )
        elif not assignment.is_active:
            assignment.is_active = True
            assignment.save(update_fields=['is_active', 'updated_at'])
    return assignment


SURNAME_PARTICLES = {'de', 'del', 'dela', 'della', 'delos', 'de los', 'la', 'los', 'las', 'san', 'santa', 'santo', 'sta', 'sto',
                      'da', 'das', 'do', 'dos', 'van', 'von', 'mac', 'mc'}


def split_instructor_name(full_name):
    """'Juan M. Dela Cruz' -> ('Juan', 'Dela Cruz'); middle initials are dropped and surname particles stay with the surname."""
    parts = full_name.replace(',', ' ').split()
    if len(parts) < 2:
        return full_name.strip(), ''
    start = len(parts) - 1
    while start > 1 and parts[start - 1].lower().strip('.') in SURNAME_PARTICLES:
        start -= 1
    given = [p for p in parts[:start] if len(p.strip('.')) > 1] or parts[:1]
    return ' '.join(given), ' '.join(parts[start:])


def create_teacher(school, data):
    """Create a teacher account from cleaned TeacherAccountForm data.

    Returns (user, profile, temporary password, the address it was emailed to or ''). The teacher must replace the
    temporary password at first sign-in; it expires after TEMP_PASSWORD_DAYS days (accounts/services/temporary_passwords).
    """
    password = temporary_passwords.generate()
    with transaction.atomic():
        user = User.objects.create_user(
            username=data['email'], email=data['email'], password=password,
            first_name=data['first_name'], last_name=data['last_name'],
        )
        profile = user.profile  # created by the post_save signal
        profile.role = 'teacher'
        profile.school = school
        profile.employee_number = data['employee_number'] or None
        profile.designation = data['designation'] or 'Teacher'
        profile.position_title = data['designation'] or 'Teacher'
        profile.teaching_area = data['teaching_area']
        profile.employment_status = 'Regular_Permanent'
        profile.institutional_email = data['email']
        profile.must_change_password = True
        if data['email'].endswith('@deped.gov.ph'):
            profile.deped_email = data['email']
        profile.save()
        user.groups.add(Group.objects.get_or_create(name='Teacher')[0])
    emailed = temporary_passwords.deliver(user, password)
    return user, profile, password, emailed


TEACHER_IMPORT_COLUMNS = ['first_name', 'last_name', 'email', 'employee_number', 'position', 'teaching_area']


def import_rows(school, raw_rows):
    """Validate teacher rows as one batch (addresses and employee numbers must not collide). No teacher twice (objective
    1): a name that already has a teacher account in the school, or that the file lists twice, is Duplicated."""
    reserved, seen_employee, seen_names, results = set(), set(), {}, []
    accounts = {}                                     # every account of the school, whatever its role: one person, one account
    for first, last, username, role in UserProfile.objects.filter(school=school).values_list(
            'user__first_name', 'user__last_name', 'user__username', 'role'):
        accounts.setdefault((' '.join((first or '').lower().split()), ' '.join((last or '').lower().split())),
                            f'{username}, {dict(UserProfile.ROLE_CHOICES).get(role, role)}')
    for raw in raw_rows:
        data = {
            'first_name': raw.get('first_name', ''),
            'last_name': raw.get('last_name', ''),
            'email': raw.get('email', ''),
            'employee_number': raw.get('employee_number', ''),
            'designation': raw.get('position', '') or raw.get('designation', ''),
            'teaching_area': raw.get('teaching_area', ''),
        }
        data = {k: str(v or '').strip() for k, v in data.items()}
        form = TeacherAccountForm(data, school=school, reserved=reserved)
        errors = []
        if form.is_valid():
            cleaned = form.cleaned_data
            name = (cleaned['first_name'].lower(), cleaned['last_name'].lower())
            if name in accounts:
                errors.append(f'Duplicated: {cleaned["first_name"]} {cleaned["last_name"]} already has an account ({accounts[name]}).')
            elif name in seen_names:
                errors.append(f'Duplicated: {cleaned["first_name"]} {cleaned["last_name"]} is listed twice in this file (row {seen_names[name]}).')
            elif cleaned['employee_number'] and cleaned['employee_number'] in seen_employee:
                errors.append('Duplicated: this employee number is listed twice in this file.')
            else:
                seen_names[name] = len(results) + 1
                reserved.add(cleaned['email'])
                if cleaned['employee_number']:
                    seen_employee.add(cleaned['employee_number'])
        else:
            for field, field_errors in form.errors.items():
                label = '' if field == '__all__' else f'{field.replace("_", " ").capitalize()}: '
                errors.extend(f'{label}{e}' for e in field_errors)
        results.append({
            'data': data,
            'cleaned': form.cleaned_data if not errors else None,
            'email': form.cleaned_data.get('email', '') if not errors else data['email'],
            'generated': not errors and not data['email'],
            'errors': errors,
        })
    return results


def create_teachers(school, raw_rows):
    """Create every row of a reviewed teacher list that still checks out, as one batch. (created, skipped): created
    holds each new account's name, username and temporary password; skipped holds the rows with errors."""
    created, skipped = [], []
    with transaction.atomic():
        for row in import_rows(school, raw_rows[:500]):
            if row['errors']:
                skipped.append(row)
                continue
            user, profile, password, emailed = create_teacher(school, row['cleaned'])
            created.append({'name': user.get_full_name(), 'username': user.username, 'password': password, 'emailed': emailed})
    return created, skipped


def reset_password(teacher):
    """A new temporary password for the teacher (a UserProfile), which they replace at their next sign-in. ARMS emails it
    to them. Returns (password, the address it was emailed to or '')."""
    password = temporary_passwords.generate()
    teacher.user.set_password(password)
    teacher.user.save()
    teacher.must_change_password = True
    teacher.save(update_fields=['must_change_password', 'updated_at'])
    return password, temporary_passwords.deliver(teacher.user, password, reset=True)


def toggle(teacher):
    """Turn the teacher's account off when it is on, on when it is off. Returns 'activated' or 'deactivated'."""
    teacher.is_active = not (teacher.is_active and teacher.user.is_active)
    teacher.user.is_active = teacher.is_active
    teacher.user.save()
    teacher.save()
    return 'activated' if teacher.is_active else 'deactivated'


def teacher_rows(school, current_sy):
    """The school's teacher accounts, active first, each with its classes this school year and its teaching load."""
    teachers = list(
        UserProfile.objects.filter(role='teacher', school=school)
        .select_related('user').order_by('-is_active', 'user__last_name', 'user__first_name')
    )
    classes = {}
    if current_sy:
        assignments = ClassAssignment.objects.filter(
            school_year=current_sy, section__school=school, is_active=True
        ).select_related('section', 'subject')
        for a in assignments:
            classes.setdefault(a.teacher_id, []).append(f'{a.subject.subject_code} — {a.section.section_name}')
    load = {o['user_id']: o for o in teacher_options(school, current_sy)}
    for t in teachers:
        t.classes = sorted(classes.get(t.user_id, []))
        t.account_active = t.is_active and t.user.is_active
        t.load = load.get(t.user_id)
        # share of a full DepEd teaching load (6 hours a day, 30 a week)
        t.load_percent = min(100, round(t.load['minutes'] * 100 / (30 * 60))) if t.load else 0
    return teachers
