"""A subject class list (the registrar's CSV with header rows, then "Student No." and the learners): read it, show
what importing it would do, then create the section, subject, class and enrollments."""
import csv

from django.db import transaction
from django.db.models import Max

from academics.models import GradeLevel, Section, Subject
from accounts.models import UserProfile
from enrollment.models import Enrollment
from scheduling.models import ClassAssignment
from students.models import Student

from . import ACTIVE_ENROLLMENT
from .staff import assign_class


def parse(text):
    """Read the registrar's class list CSV into header details and student rows."""
    lines = text.replace('\r\n', '\n').split('\n')
    header_info = {}
    student_start_row = None

    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue

        if 'LIST OF STUDENTS' in line.upper():
            parts = [p.strip().strip('"') for p in line.split(',')]
            if len(parts) >= 2 and parts[1]:
                header_info['semester'] = parts[1]
            if len(parts) >= 3 and parts[2]:
                header_info['school_year'] = parts[2]
            continue

        if 'Student No.' in line:
            student_start_row = i + 1
            break

        parts = [p.strip().strip('"') for p in line.split(',')]
        parts_clean = [p for p in parts if p]

        if len(parts_clean) >= 2:
            for j, part in enumerate(parts_clean):
                if part == 'Program' and j + 1 < len(parts_clean):
                    header_info['program'] = parts_clean[j + 1]
                elif part == 'Subject Code' and j + 1 < len(parts_clean):
                    header_info['subject_code'] = parts_clean[j + 1]
                elif part == 'Year' and j + 1 < len(parts_clean):
                    header_info['year_level'] = parts_clean[j + 1]
                elif part == 'Section' and j + 1 < len(parts_clean):
                    header_info['section_name'] = parts_clean[j + 1]
                elif part == 'Subject Title' and j + 1 < len(parts_clean):
                    header_info['subject_name'] = parts_clean[j + 1]
                elif part == 'Instructor' and j + 1 < len(parts_clean):
                    header_info['instructor_name'] = parts_clean[j + 1]
                elif part == 'Time and Days' and j + 1 < len(parts_clean):
                    header_info['schedule'] = parts_clean[j + 1]
                elif 'Semester' in part and j + 1 < len(parts_clean):
                    header_info['semester'] = parts_clean[j + 1]
                elif 'Hours' in part and j + 1 < len(parts_clean):
                    header_info['hours_per_week'] = parts_clean[j + 1]

    students = []
    if student_start_row is not None:
        for row in csv.reader(lines[student_start_row:]):
            if len(row) < 2:
                continue
            student_id, student_name = row[0].strip(), row[1].strip()
            if not student_id or not student_name:
                continue
            name_parts = student_name.split(',')
            students.append({
                'student_id': student_id,
                'last_name': name_parts[0].strip(),
                'first_name': name_parts[1].strip() if len(name_parts) > 1 else '',
            })

    year_level = header_info.get('year_level', '1st')
    digits = ''.join(filter(str.isdigit, year_level))
    grade_number = int(digits) if digits else 1

    return {
        'header': header_info,
        'students': students,
        'has_student_header': student_start_row is not None,
        'section_name': header_info.get('section_name', 'Default'),
        'subject_code': header_info.get('subject_code', 'UNKNOWN')[:25],
        'subject_name': header_info.get('subject_name', 'Unknown Subject')[:200],
        'instructor_name': header_info.get('instructor_name', ''),
        'grade_number': grade_number,
        'grade_name': f'Grade {grade_number}',
    }


def problem(parsed):
    """What keeps a read class list from being imported, or None."""
    if not parsed['has_student_header']:
        return 'This file has no "Student No." header row, so the student list could not be found.'
    if not parsed['students']:
        return 'No students were found under the "Student No." header.'
    if 'section_name' not in parsed['header']:
        return 'The file does not name a Section. Check the "Year, …, Section, …" row.'
    if 'subject_code' not in parsed['header']:
        return 'The file does not name a Subject Code. Check the "Program, …, Subject Code, …" row.'
    return None


def match_instructor(school, instructor_name):
    """Teacher account whose first and last name appear in the CSV instructor name."""
    name_parts = instructor_name.split()
    if len(name_parts) < 2:
        return None
    profile = UserProfile.objects.filter(
        role='teacher', school=school, is_active=True,
        user__first_name__icontains=name_parts[0],
        user__last_name__icontains=name_parts[-1],
    ).select_related('user').first()
    return profile.user if profile else None


def find_records(school, current_sy, parsed):
    """What the class list refers to that already exists (nothing is written)."""
    grade_level = GradeLevel.objects.filter(school=school, grade_number=parsed['grade_number']).first()
    subject = Subject.objects.filter(subject_code=parsed['subject_code'], school=school).first()
    section = Section.objects.filter(
        section_name__iexact=parsed['section_name'], school=school,
        school_year=current_sy, grade_level=grade_level,
    ).first() if grade_level else None
    return grade_level, subject, section


def preview(school, current_sy, parsed):
    """Describe what importing the class list would do."""
    grade_level, subject, section = find_records(school, current_sy, parsed)

    ids = [s['student_id'] for s in parsed['students']]
    known = set(Student.objects.filter(lrn__in=ids).values_list('lrn', flat=True))
    enrolled = {
        e.student.lrn: e for e in Enrollment.objects.filter(
            student__lrn__in=ids, school_year=current_sy
        ).select_related('student', 'section')
    }
    counts = {'new': 0, 'existing': 0, 'elsewhere': 0, 'duplicate': 0}
    seen = set()
    rows = []
    for s in parsed['students']:
        enrollment = enrolled.get(s['student_id'])
        if s['student_id'] in seen:
            state, note = 'duplicate', 'Duplicated: listed twice in this file'
        elif enrollment and section and enrollment.section_id == section.id:
            state, note = 'duplicate', 'Duplicated: already enrolled in this section'
        elif enrollment:
            state, note = 'elsewhere', f'Already enrolled in {enrollment.section.section_name} — stays there'
        elif s['student_id'] in known:
            state, note = 'new', 'Existing student — will be enrolled'
        else:
            state, note = 'new', 'New student — will be created and enrolled'
        seen.add(s['student_id'])
        counts[state] += 1
        rows.append({**s, 'state': state, 'note': note})

    # the discipline the subject counts under on the School Head's pages: its own, or the one a new subject will get
    from academics.subject_catalog import DISCIPLINES, explain, family_for
    if subject and subject.subject_family_id:
        discipline = {'name': subject.subject_family.family_name, 'why': 'The subject already belongs to it.'}
    else:
        family, match = family_for(school, parsed['subject_name'], parsed['subject_code'])
        discipline = {'name': family.family_name if family else DISCIPLINES[match.key][0], 'why': explain(match, family)} if match else None
    # the whole file is a duplicate when its class is already in ARMS and every learner in it is already enrolled there
    class_exists = bool(section and subject and ClassAssignment.objects.filter(
        section=section, subject=subject, school_year=current_sy, is_active=True).exists())
    return {
        'grade_level': grade_level,
        'subject': subject,
        'section': section,
        'rows': rows,
        'counts': counts,
        'all_duplicate': class_exists and not counts['new'] and not counts['elsewhere'],
        'discipline': discipline,
        'matched_teacher': match_instructor(school, parsed['instructor_name']) if parsed['instructor_name'] else None,
    }


def import_list(school, current_sy, parsed, teacher_user, by):
    """Create/update the section, subject, class assignment and enrollments. by: the registrar importing."""
    grade_level, subject, section = find_records(school, current_sy, parsed)
    grade_number = parsed['grade_number']

    with transaction.atomic():
        if not grade_level:
            max_sort = GradeLevel.objects.aggregate(Max('sort_order'))['sort_order__max'] or 0
            max_num = GradeLevel.objects.aggregate(Max('grade_number'))['grade_number__max'] or 0
            grade_level = GradeLevel.objects.create(
                school=school,
                grade_code=f"G{grade_number}",
                grade_name=parsed['grade_name'],
                grade_number=grade_number if not GradeLevel.objects.filter(grade_number=grade_number).exists() else max_num + 1,
                level_category='SHS' if grade_number <= 12 else 'COLLEGE',
                is_senior_high=grade_number <= 12,
                sort_order=max_sort + 1,
            )

        if not subject:
            subject = Subject.objects.create(
                subject_code=parsed['subject_code'], school=school,
                subject_name=parsed['subject_name'], grade_level=grade_level, is_active=True,
            )
        elif not subject.subject_family_id:
            subject.save()                       # saving gives it its discipline (academics/subject_catalog.py)

        action = 'updated'
        if not section:
            section = Section.objects.create(
                section_name=parsed['section_name'][:60], school=school,
                grade_level=grade_level, school_year=current_sy, is_active=True,
            )
            action = 'created'

        if teacher_user:
            assign_class(section, subject, teacher_user, current_sy, created_by=by)

        new_count = existing_count = elsewhere_count = 0
        error_rows = []
        seen = set()
        for s in parsed['students']:
            if s['student_id'] in seen:
                continue
            seen.add(s['student_id'])
            try:
                with transaction.atomic():
                    student, _ = Student.objects.update_or_create(
                        lrn=s['student_id'],
                        defaults={'first_name': s['first_name'][:100], 'last_name': s['last_name'][:100]},
                    )
                    # A student has one enrollment per school year
                    enrollment = Enrollment.objects.filter(student=student, school_year=current_sy).first()
                    if enrollment and enrollment.section_id == section.id:
                        if enrollment.status not in ACTIVE_ENROLLMENT:
                            enrollment.status = 'Enrolled'
                            enrollment.save()
                        existing_count += 1
                    elif enrollment:
                        elsewhere_count += 1
                    else:
                        Enrollment.objects.create(
                            student=student, section=section, school_year=current_sy,
                            status='Enrolled', created_by=by,
                        )
                        new_count += 1
            except Exception as e:
                error_rows.append(f"Student {s['student_id']}: {e}")

        section.current_enrollment_count = Enrollment.objects.filter(
            section=section, school_year=current_sy, status__in=ACTIVE_ENROLLMENT
        ).count()
        section.save()

    return {
        'section': section, 'subject': subject, 'action': action,
        'new': new_count, 'existing': existing_count, 'elsewhere': elsewhere_count, 'errors': error_rows,
    }
