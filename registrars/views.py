"""The Registrar portal's pages. Each view reads the request, calls the registrar's services (registrars/services/)
and renders; the audit log entries and the messages on the page are written here."""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST
from functools import wraps
import csv
import json

from accounts.models import UserProfile
from accounts.teacher_accounts import TeacherAccountForm, school_email_domain, suggest_teacher_email
from academics.models import SchoolYear, Quarter, Section, Subject
from scheduling.models import ClassAssignment
from grades.review import review_classes
from communication.models import Notification
from core import grading_policy
from core import periods as P

from core.caching import cache_page_for_user, remember_filters

from . import views_enrollment
from .services import class_lists, staff
from .services import dashboard as registrar_dashboard
from .services import grade_validation as gv
from .services import sections as section_service
from .services import teacher_import as teacher_import_file
from .services.grade_validation import GRADE_STATES, WAITING_ON_TEACHER, plural

MAX_UPLOAD_BYTES = 1024 * 1024  # class lists and teacher lists are small text files


# =============================================================================
# SHARED HELPERS
# =============================================================================

def registrar_required(view):
    """Only signed-in registrars may open the registrar portal."""
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        profile = getattr(request.user, 'profile', None)
        if not profile or profile.role != 'registrar':
            messages.error(request, 'Access denied.')
            return redirect('signin')
        return view(request, *args, **kwargs)
    return wrapper


def _current_school_year(school):
    return SchoolYear.objects.filter(school=school, is_current=True).first()


def _log(request, action_type, resource_id, description, resource_type='UserProfile'):
    try:
        from audit.models import ActivityLog
        ActivityLog.objects.create(
            user=request.user,
            user_name=request.user.get_full_name() or request.user.username,
            user_role='registrar', action_type=action_type,
            resource_type=resource_type, resource_id=str(resource_id),
            details_json={'description': description},
            ip_address=request.META.get('REMOTE_ADDR', '127.0.0.1'),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
        )
    except Exception:
        pass


def _read_upload(request, field='csv_file'):
    """Text of an uploaded CSV, or (None, error)."""
    upload = request.FILES.get(field)
    if not upload:
        return None, 'Please select a CSV file.'
    if upload.size > MAX_UPLOAD_BYTES:
        return None, 'That file is too large. CSV files here should be under 1 MB.'
    try:
        return upload.read().decode('utf-8-sig'), None
    except UnicodeDecodeError:
        return None, 'That file is not a readable CSV. Save it as "CSV UTF-8" and try again.'


# =============================================================================
# DASHBOARD
# =============================================================================

@registrar_required
@cache_page_for_user()
def dashboard(request):
    """Where the grading period's grades stand (overall and by grade level) and what needs the registrar now."""
    school = request.user.profile.school
    current_sy = _current_school_year(school)
    numbers = registrar_dashboard.numbers(school, current_sy)

    periods = list(Quarter.objects.filter(school_year=current_sy).order_by('quarter_number')) if current_sy else []
    current_period = P.current(periods)
    rows = gv.overview(school, current_sy, current_period, periods) if current_period else []
    summary = registrar_dashboard.period_summary(current_period, rows)

    return render(request, 'registrars/dashboard.html', {
        'school': school,
        'current_sy': current_sy,
        'current_period': current_period,
        'current_period_name': P.name(current_period),
        'numbers': numbers,
        'period': summary,
        'ring': registrar_dashboard.ring(summary),
        'enrolled': registrar_dashboard.enrollment_by_grade(school, current_sy) if current_sy else [],
        'waiting': sum(1 for r in rows if r['state'] in ('not_started', 'encoding', 'ready')),
        'returned': sum(1 for r in rows if r['state'] == 'returned'),
        'ready_to_validate': sum(1 for r in rows if r['state'] == 'submitted') if current_period and not current_period.is_grades_locked else 0,
        'todo': registrar_dashboard.todo(current_period, rows, numbers),
        'grade_levels': registrar_dashboard.by_grade_level(rows),
        'encode_days': P.deadline_info(current_period) if current_period else (None, False),
        'validate_days': P.deadline_info(current_period, field='grade_validation_deadline') if current_period else (None, False),
    })


# =============================================================================
# CLASS LIST UPLOAD  (upload -> preview -> confirm; the reading is in registrars/services/class_lists.py)
# =============================================================================

@registrar_required
def upload_class_list(request):
    """Enrollment: a section's SF1 from LIS (or a subject class list CSV), reviewed, then confirmed."""
    school = request.user.profile.school
    current_sy = _current_school_year(school)

    if not current_sy:
        messages.error(request, 'No active school year.')
        return redirect('registrars:dashboard')

    if request.method == 'POST' and (request.FILES.get('sf1_file') or request.POST.get('action') == 'confirm_sf1'):
        return views_enrollment.sf1_post(request, school, current_sy, teacher_options=staff.teacher_options(school, current_sy),
                                         teacher_user=staff.school_teacher_user)

    if request.method == 'POST':
        confirming = request.POST.get('action') == 'confirm'
        if confirming:
            text, error = request.POST.get('payload', ''), None
            if not text.strip() or len(text.encode('utf-8')) > MAX_UPLOAD_BYTES:
                error = 'The class list could not be read again. Please upload it once more.'
        else:
            text, error = _read_upload(request)

        parsed = class_lists.parse(text) if not error else None
        if parsed:
            error = class_lists.problem(parsed)

        if error:
            messages.error(request, error)
            return redirect('registrars:upload_class_list')

        if not confirming:
            preview = class_lists.preview(school, current_sy, parsed)
            return render(request, 'registrars/class_list/preview.html', {
                'current_sy': current_sy,
                'parsed': parsed,
                'preview': preview,
                'payload': text,
                'teacher_options': staff.teacher_options(school, current_sy),
                'file_name': request.FILES['csv_file'].name,
            })

        # ----- confirmed: import -----
        if class_lists.preview(school, current_sy, parsed)['all_duplicate']:
            messages.error(request, f'Duplicated: the class {parsed["subject_code"]} of {parsed["section_name"]} and every learner in '
                                    'this file are already in ARMS, so nothing was imported.')
            return redirect('registrars:upload_class_list')
        choice = request.POST.get('teacher', '')
        teacher_user = staff.school_teacher_user(school, choice)
        try:
            result = class_lists.import_list(school, current_sy, parsed, teacher_user, request.user)
        except Exception as e:
            messages.error(request, f'Error processing file: {e}')
            return redirect('registrars:upload_class_list')

        section, subject = result['section'], result['subject']
        summary = (
            f'Section "{section.section_name}" {result["action"]} for {subject.subject_code}: '
            f'{result["new"]} enrolled, {result["existing"]} already in the section'
        )
        if result['elsewhere']:
            summary += f', {result["elsewhere"]} left in their current section'
        summary += '.'
        if teacher_user:
            summary += f' Assigned to {teacher_user.get_full_name() or teacher_user.username}.'
        messages.success(request, summary)
        _log(request, 'IMPORT', section.id, f'Class list import: {subject.subject_code} — {section.section_name}', 'Section')

        if result['errors']:
            detail = '; '.join(result['errors'][:3])
            if len(result['errors']) > 3:
                detail += f' ... and {len(result["errors"]) - 3} more'
            messages.warning(request, f'{len(result["errors"])} row(s) could not be imported: {detail}')

        if choice == 'new':
            # Create the instructor's account next; it is assigned to this class on save.
            first, last = staff.split_instructor_name(parsed['instructor_name'])
            query = urlencode({'first_name': first, 'last_name': last, 'section': section.id, 'subject': subject.id})
            return redirect(f"{reverse('registrars:teacher_create')}?{query}")
        if not teacher_user:
            messages.warning(request, f'{subject.subject_code} in {section.section_name} has no teacher yet. Assign one below.')
        return redirect('registrars:section_detail', section_id=section.id)

    return render(request, 'registrars/class_list/upload.html', {'current_sy': current_sy, 'school': school})


# =============================================================================
# SECTIONS
# =============================================================================

@registrar_required
@cache_page_for_user()
def section_list(request):
    """View all sections with enrollment counts and teacher assignments."""
    school = request.user.profile.school
    current_sy = _current_school_year(school)
    return render(request, 'registrars/sections/list.html', section_service.section_rows(school, current_sy))


def _school_section(request, section_id):
    return get_object_or_404(
        Section.objects.select_related('grade_level', 'school_year', 'adviser'),
        id=section_id, school=request.user.profile.school,
    )


@registrar_required
def section_detail(request, section_id):
    """Roster, classes and teacher assignment for one section."""
    school = request.user.profile.school
    section = _school_section(request, section_id)

    if request.method == 'POST':
        action = request.POST.get('action')

        if action in ('assign_teacher', 'add_class'):
            teacher = staff.school_teacher_user(school, request.POST.get('teacher'))
            subject = section_service.school_subject(school, request.POST.get('subject', ''))
            if not teacher:
                messages.error(request, 'Choose an active teacher of your school.')
            elif not subject:
                messages.error(request, 'Choose a subject.')
            else:
                staff.assign_class(section, subject, teacher, section.school_year, created_by=request.user)
                _log(request, 'ASSIGN_TEACHER', section.id,
                     f'{teacher.username} -> {subject.subject_code} — {section.section_name}', 'Section')
                messages.success(request, f'{subject.subject_code} is now handled by {teacher.get_full_name() or teacher.username}.')

        elif action == 'remove_class':
            assignment = section_service.remove_class(section, request.POST.get('assignment', ''))
            if assignment:
                messages.success(request, f"{assignment.subject.subject_code} removed from this section's classes.")

        elif action == 'set_adviser':
            adviser_id = request.POST.get('teacher')
            adviser = staff.school_teacher_user(school, adviser_id) if adviser_id else None
            if adviser_id and not adviser:
                messages.error(request, 'Choose an active teacher of your school.')
            else:
                section_service.set_adviser(section, adviser)
                messages.success(request, f'Adviser set to {adviser.get_full_name()}.' if adviser else 'Adviser cleared.')

        elif action in ('move_student', 'drop_student', 'restore_student'):
            enrollment = section_service.section_enrollment(section, request.POST.get('enrollment', ''))
            if not enrollment:
                messages.error(request, 'That student is not in this section.')
            elif action == 'move_student':
                target = section_service.move_target(school, section, request.POST.get('target', ''))
                if not target:
                    messages.error(request, 'Choose a section to move the student to.')
                else:
                    section_service.move_learner(enrollment, section, target, request.user)
                    _log(request, 'MOVE_STUDENT', enrollment.id,
                         f'{enrollment.student.lrn}: {section.section_name} -> {target.section_name}', 'Enrollment')
                    messages.success(request, f'{enrollment.student.last_name}, {enrollment.student.first_name} moved to {target.section_name}.')
            else:
                new_status = 'Dropped' if action == 'drop_student' else 'Enrolled'
                section_service.set_learner_status(enrollment, new_status, request.user, request.POST.get('reason', '').strip()[:255])
                _log(request, 'UPDATE_ENROLLMENT', enrollment.id, f'{enrollment.student.lrn} -> {new_status}', 'Enrollment')
                verb = 'dropped from' if new_status == 'Dropped' else 'restored to'
                messages.success(request, f'{enrollment.student.last_name}, {enrollment.student.first_name} {verb} {section.section_name}.')

        return redirect('registrars:section_detail', section_id=section.id)

    return render(request, 'registrars/sections/detail.html', section_service.detail(school, section))


# =============================================================================
# TEACHER ACCOUNTS  (the accounts and loads are in registrars/services/staff.py)
# =============================================================================

def _school_teacher(request, profile_id):
    return get_object_or_404(
        UserProfile.objects.select_related('user'),
        id=profile_id, role='teacher', school=request.user.profile.school,
    )


def _pending_class(request, school, current_sy):
    """Section + subject a new teacher should be assigned to (set by the class list upload)."""
    data = request.POST if request.method == 'POST' else request.GET
    section_id, subject_id = data.get('section'), data.get('subject')
    if not (current_sy and str(section_id).isdigit() and str(subject_id).isdigit()):
        return None
    section = Section.objects.filter(id=section_id, school=school, school_year=current_sy).first()
    subject = Subject.objects.filter(id=subject_id, school=school).first()
    return {'section': section, 'subject': subject} if section and subject else None


@registrar_required
@cache_page_for_user()
def teacher_list(request):
    """Teacher accounts of the registrar's school with their classes this school year."""
    school = request.user.profile.school
    current_sy = _current_school_year(school)
    teachers = staff.teacher_rows(school, current_sy)

    active = [t for t in teachers if t.account_active]
    return render(request, 'registrars/teachers/list.html', {
        'teachers': teachers,
        'current_sy': current_sy,
        'total_teachers': len(teachers),
        'active_teachers': len(active),
        'inactive_teachers': len(teachers) - len(active),
        'without_classes': sum(1 for t in active if not t.classes),
        'pending_password': sum(1 for t in active if t.must_change_password),
    })


@registrar_required
def teacher_create(request):
    """Create a teacher account for the registrar's own school."""
    school = request.user.profile.school
    current_sy = _current_school_year(school)
    pending = _pending_class(request, school, current_sy)

    form = TeacherAccountForm(request.POST or None, school=school, initial={
        'first_name': request.GET.get('first_name', ''),
        'last_name': request.GET.get('last_name', ''),
        'designation': 'Teacher',
    })
    if request.method == 'POST' and form.is_valid():
        user, profile, password, emailed = staff.create_teacher(school, form.cleaned_data)
        assigned = ''
        if pending:
            staff.assign_class(pending['section'], pending['subject'], user, current_sy, created_by=request.user)
            assigned = f" and assigned to {pending['subject'].subject_code} in {pending['section'].section_name}"

        _log(request, 'CREATE_USER', profile.id, f'Created teacher account {user.username}{assigned}')
        messages.success(
            request,
            f'Teacher account created for {user.get_full_name()}{assigned}. '
            f'Username: {user.username} — Temporary password: {password} '
            + (f'(also emailed to {emailed}; ' if emailed else '(shown only once and NOT emailed, so give it to them; ')
            + 'the teacher sets their own password at first sign-in).'
        )
        if pending:
            return redirect('registrars:section_detail', section_id=pending['section'].id)
        return redirect('registrars:teacher_list')

    return render(request, 'registrars/teachers/create.html', {
        'form': form,
        'school': school,
        'email_domain': school_email_domain(school),
        'pending': pending,
    })


@registrar_required
def teacher_import(request):
    """Create many teacher accounts from SF7, the ARMS template or a CSV: upload -> review -> confirm -> credentials."""
    school = request.user.profile.school

    if request.GET.get('template') == 'csv':
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="teachers_template.csv"'
        writer = csv.writer(response)
        writer.writerow(staff.TEACHER_IMPORT_COLUMNS)
        writer.writerow(['Maria Clara', 'Dela Cruz', '', 'EMP-0001', 'Teacher II', 'Mathematics'])
        writer.writerow(['Jose', 'Rizal', 'jose.rizal@example.com', '', 'Teacher I', 'Filipino'])
        return response
    if request.GET.get('template'):
        response = HttpResponse(teacher_import_file.template_xlsx(school.school_name, school_email_domain(school)),
                                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = 'attachment; filename="ARMS teacher template.xlsx"'
        return response

    if request.method == 'POST' and request.POST.get('action') == 'confirm':
        try:
            raw_rows = json.loads(request.POST.get('payload', '[]'))
            if not (isinstance(raw_rows, list) and all(isinstance(r, dict) for r in raw_rows)):
                raise ValueError
        except ValueError:
            messages.error(request, 'The teacher list could not be read again. Please upload it once more.')
            return redirect('registrars:teacher_import')

        created, skipped = staff.create_teachers(school, raw_rows)
        if created:
            _log(request, 'CREATE_USER', '', f'Bulk import created {len(created)} teacher accounts')
        return render(request, 'registrars/teachers/import_result.html', {
            'created': created, 'skipped': skipped, 'school': school,
        })

    if request.method == 'POST':
        upload = request.FILES.get('csv_file')
        try:
            rows, skipped, kind = teacher_import_file.read(upload)
        except teacher_import_file.TeacherFileError as exc:
            messages.error(request, str(exc))
            return redirect('registrars:teacher_import')

        results = staff.import_rows(school, rows)
        return render(request, 'registrars/teachers/import_preview.html', {
            'results': results,
            'ready_count': sum(1 for r in results if not r['errors']),
            'error_count': sum(1 for r in results if r['errors']),
            'payload': json.dumps(rows),
            'file_name': upload.name, 'file_kind': kind, 'skipped': skipped,
            'school': school,
        })

    return render(request, 'registrars/teachers/import.html', {
        'school': school, 'email_domain': school_email_domain(school), 'columns': staff.TEACHER_IMPORT_COLUMNS,
    })


@registrar_required
def teacher_reset_password(request, profile_id):
    if request.method == 'POST':
        teacher = _school_teacher(request, profile_id)
        password, emailed = staff.reset_password(teacher)
        _log(request, 'RESET_PASSWORD', teacher.id, f'Reset password of {teacher.user.username}')
        messages.success(
            request,
            f'Password reset for {teacher.full_name}. Username: {teacher.user.username} — '
            f'Temporary password: {password} '
            + (f'(also emailed to {emailed}; ' if emailed else '(shown only once and NOT emailed, so give it to them; ')
            + 'they set their own at next sign-in).'
        )
    return redirect('registrars:teacher_list')


@registrar_required
def teacher_toggle_status(request, profile_id):
    if request.method == 'POST':
        teacher = _school_teacher(request, profile_id)
        state = staff.toggle(teacher)
        _log(request, 'UPDATE_USER', teacher.id, f'{state.capitalize()} teacher account {teacher.user.username}')
        messages.success(request, f'{teacher.full_name} {state}.')
    return redirect('registrars:teacher_list')


@registrar_required
def teacher_email_preview(request):
    """Email the system would generate for a name (used by the create form)."""
    email = suggest_teacher_email(
        request.user.profile.school, request.GET.get('first_name', ''), request.GET.get('last_name', '')
    )
    return JsonResponse({'email': email or ''})


# =============================================================================
# GRADE VALIDATION & PERIOD LOCK  (the rules are in registrars/services/grade_validation.py)
# =============================================================================

def _selected_period(request, current_sy):
    periods = list(Quarter.objects.filter(school_year=current_sy).order_by('quarter_number')) if current_sy else []
    chosen = request.GET.get('period') or request.POST.get('period')
    period = next((p for p in periods if str(p.id) == str(chosen)), None) or P.current(periods)
    return periods, period


@registrar_required
@remember_filters('registrar-grades', ['period'])
@cache_page_for_user()
def grade_validation(request):
    """Per grading period: where every class stands, validate the submitted ones, remind teachers, lock the period."""
    school = request.user.profile.school
    current_sy = _current_school_year(school)
    periods, period = _selected_period(request, current_sy)

    if request.method == 'POST' and period:
        action = request.POST.get('action')
        word = P.name(period)
        if action == 'lock':
            following = gv.lock(school, current_sy, period, request.user)
            _log(request, 'LOCK_GRADES', period.id, f'Locked grades for {word} {current_sy.year_label}', 'Quarter')
            messages.success(request, f'{word} is locked. Teachers can no longer change its grades.'
                             + (f' {P.name(following)} is now the current {P.word(school, [period]).lower()}.' if following.pk != period.pk else ''))
        elif action == 'unlock':
            gv.unlock(school, period, request.user)
            _log(request, 'UNLOCK_GRADES', period.id, f'Unlocked grades for {word} {current_sy.year_label}', 'Quarter')
            messages.success(request, f'{word} is unlocked and is the current {P.word(school, [period]).lower()} again.')
        elif period.is_grades_locked:
            messages.error(request, f'{word} is locked. Unlock it to change validation.')
        elif action == 'validate_all':
            ready, held = gv.ready_to_validate(school, current_sy, period, periods)
            for a in ready:
                count = gv.validate(a, period, request.user, tell_heads=False)
                _log(request, 'VALIDATE_GRADES', a.id, f'Validated {gv.class_name(a)} ({word}), {count} grades', 'ClassAssignment')
            done = len(ready)
            if done:
                gv.tell_heads_validated(school, period, done, request.user)
                messages.success(request, f'{done} class{plural(done)} validated for {word}.' +
                                 (f' {held} submitted class{plural(held)} need{plural(held, "", "s")} a closer look first.' if held else ''))
            elif held:
                messages.info(request, f'Nothing was validated: the {held} submitted class{plural(held)} '
                                       f'{plural(held, "have", "has")} checks to look at. Open each one to review it.')
            else:
                messages.info(request, 'No class is waiting for validation. Classes appear here once their teachers submit them.')
        elif action == 'remind_all':
            sent, skipped = gv.remind_all(school, current_sy, period, periods)
            if sent:
                _log(request, 'REMIND_TEACHERS', period.id, f'Reminded {sent} teacher(s) about {word} grades', 'Quarter')
                messages.success(request, f'Reminder sent to {sent} teacher{plural(sent, "s")}.' +
                                 (f' {skipped} already got one in the last 12 hours.' if skipped else ''))
            elif skipped:
                messages.info(request, 'Every teacher with classes to submit already got a reminder in the last 12 hours.')
            else:
                messages.info(request, 'No teacher has classes waiting to be submitted.')
        return redirect(f"{reverse('registrars:grade_validation')}?period={period.id}")

    rows = gv.overview(school, current_sy, period, periods) if period else []
    return render(request, 'registrars/grades/validation.html', {'current_sy': current_sy, **gv.summary(rows, period, periods)})


@registrar_required
def grade_class_detail(request, assignment_id, period_id):
    """One class's grades for a period with the automatic checks; validate, return or remind."""
    school = request.user.profile.school
    assignment = get_object_or_404(
        ClassAssignment.objects.select_related('section', 'section__grade_level', 'section__school', 'subject',
                                               'subject__subject_family', 'teacher', 'school_year', 'semester'),
        id=assignment_id, section__school=school,
    )
    period = get_object_or_404(Quarter, id=period_id, school_year=assignment.school_year)
    review = review_classes([assignment], period, school.passing_grade, grading_policy.key_of(school))[assignment.id]
    where, word = gv.class_name(assignment), P.name(period)

    if request.method == 'POST':
        action = request.POST.get('action')
        if period.is_grades_locked:
            messages.error(request, f'{word} is locked. Unlock it to change validation.')
        elif action == 'validate':
            if not review['can_validate']:
                messages.error(request, gv.why_not(review))
            elif review['warnings'] and request.POST.get('reviewed') != '1':
                messages.error(request, 'Confirm that you have looked at the warnings before validating.')
            else:
                count = gv.validate(assignment, period, request.user)
                _log(request, 'VALIDATE_GRADES', assignment.id, f'Validated {where} ({word}), {count} grades', 'ClassAssignment')
                messages.success(request, f'{where}: {count} {word} grade{plural(count, "s")} validated.')
        elif action == 'return':
            note = request.POST.get('note', '').strip()[:1000]
            if not note:
                messages.error(request, 'Tell the teacher what needs correcting before returning the grades.')
            elif not review['graded']:
                messages.error(request, 'There are no grades to return yet.')
            else:
                count = gv.return_grades(school, assignment, period, review, note, request.user)
                _log(request, 'RETURN_GRADES', assignment.id, f'Returned {where} ({word}): {note}', 'ClassAssignment')
                messages.success(request, f'{count} grade{plural(count, "s")} returned to {review["teacher"] or "the teacher"} with your note.')
        elif action == 'remind':
            text = gv.reminder_text(review, period)
            if not assignment.teacher_id:
                messages.error(request, 'This class has no teacher to remind.')
            elif not text:
                messages.info(request, 'There is nothing to remind the teacher about.')
            elif gv.reminded_recently(assignment):
                messages.info(request, 'A reminder about this class already went out in the last 12 hours.')
            else:
                gv.remind(assignment, period, text)
                _log(request, 'REMIND_TEACHER', assignment.id, f'Reminded the teacher of {where} ({word})', 'ClassAssignment')
                messages.success(request, f'Reminder sent to {review["teacher"]}.')
        return redirect('registrars:grade_class_detail', assignment_id=assignment.id, period_id=period.id)

    label, tone, hint = GRADE_STATES[review['state']]
    order = {'error': 0, 'warn': 1, 'info': 2, 'ok': 3}
    validate_days, validate_overdue = P.deadline_info(period, field='grade_validation_deadline')
    return render(request, 'registrars/grades/class_detail.html', {
        'assignment': assignment,
        'period': period,
        'period_name': word,
        'review': review,
        'checks': sorted(review['checks'], key=lambda c: order[c['level']]),
        'state_label': label, 'state_tone': tone, 'state_hint': hint,
        'passing': school.passing_grade,
        'prev_label': P.short(review['previous_period']),
        'has_components': any(l['qa'] is not None for l in review['learners']),
        'can_remind': review['state'] in WAITING_ON_TEACHER and bool(assignment.teacher_id),
        'reminder_text': gv.reminder_text(review, period),
        'why_not': '' if review['can_validate'] else gv.why_not(review),
        'mixed_status': len(review['statuses']) > 1,
        'validate_days': validate_days, 'validate_overdue': validate_overdue,
    })


# =============================================================================
# NOTIFICATION BELL
# =============================================================================

NOTE_ICONS = {'GRADE_SUBMITTED': 'fi-rr-paper-plane', 'GRADE_VALIDATED': 'fi-rr-badge-check', 'GRADE_RETURNED': 'fi-rr-undo'}


@registrar_required
def grade_updates(request):
    """What needs the registrar in the current period, plus their notifications (the bell)."""
    school = request.user.profile.school
    current_sy = _current_school_year(school)
    periods = list(Quarter.objects.filter(school_year=current_sy).order_by('quarter_number')) if current_sy else []
    current = P.current(periods)
    reminders = gv.bell_reminders(school, current_sy, current, periods)
    notes = []
    for n in Notification.objects.filter(recipient=request.user, is_dismissed=False).order_by('-created_at')[:8]:
        notes.append({'id': n.id, 'title': n.title, 'message': n.message, 'unread': not n.is_read,
                      'url': reverse('registrars:open_notification', args=[n.id]) if n.action_url else '',
                      'when': timezone.localtime(n.created_at).strftime('%b %d, %I:%M %p'),
                      'icon': NOTE_ICONS.get(n.notification_type, 'fi-rr-bell')})
    unread = Notification.objects.filter(recipient=request.user, is_read=False, is_dismissed=False).count()
    # csrf: a fresh token (and cookie) for the bell's buttons; the page itself may come from the cache, which sets none
    return JsonResponse({'period': P.name(current), 'reminders': reminders, 'notifications': notes, 'csrf': get_token(request),
                         'count': len(reminders) + unread})


@registrar_required
def open_notification(request, notification_id):
    n = get_object_or_404(Notification, id=notification_id, recipient=request.user)
    if not n.is_read:
        n.is_read, n.read_at = True, timezone.now()
        n.save(update_fields=['is_read', 'read_at'])
    if n.action_url and url_has_allowed_host_and_scheme(n.action_url, {request.get_host()}):
        return redirect(n.action_url)
    return redirect('registrars:grade_validation')


@registrar_required
@require_POST
def read_all_notifications(request):
    Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True, read_at=timezone.now())
    return JsonResponse({'ok': True})
