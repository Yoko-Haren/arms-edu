"""Sections: the list with enrollment counts and teachers, one section's roster and classes, and what the registrar
changes in a section (its classes, its adviser, and moving, dropping or restoring a learner)."""
from django.db.models import Count

from academics.models import Section, Subject
from enrollment.models import Enrollment
from scheduling.models import ClassAssignment

from . import ACTIVE_ENROLLMENT
from .staff import teacher_options


def section_rows(school, current_sy):
    """The Sections page: every section of the school year with its learners, teachers and subjects, and the totals."""
    sections = Section.objects.filter(
        school=school, school_year=current_sy,
    ).select_related('grade_level', 'adviser').order_by('grade_level__sort_order', 'section_name')

    enrolled = dict(
        Enrollment.objects.filter(section__in=sections, school_year=current_sy, status__in=ACTIVE_ENROLLMENT)
        .values_list('section_id').annotate(total=Count('id'))
    )
    by_section = {}
    for a in ClassAssignment.objects.filter(
        section__in=sections, school_year=current_sy, is_active=True
    ).select_related('teacher', 'subject'):
        by_section.setdefault(a.section_id, []).append(a)

    section_data = []
    for s in sections:
        enrolled_count = enrolled.get(s.id, 0)
        teachers_list, subjects_list, seen_teachers = [], [], set()
        for a in by_section.get(s.id, []):
            if a.teacher_id not in seen_teachers:
                teachers_list.append({'name': a.teacher.get_full_name() or a.teacher.username, 'email': a.teacher.email})
                seen_teachers.add(a.teacher_id)
            subjects_list.append({'code': a.subject.subject_code, 'name': a.subject.subject_name})

        is_full = enrolled_count >= s.max_capacity if s.max_capacity > 0 else False
        section_data.append({
            'section': s,
            'enrolled_count': enrolled_count,
            'max_capacity': s.max_capacity,
            'fill': min(100, round(enrolled_count * 100 / s.max_capacity)) if s.max_capacity else 0,
            'teachers': teachers_list,
            'subjects': sorted(subjects_list, key=lambda x: x['code']),
            'adviser': (s.adviser.get_full_name() or s.adviser.username) if s.adviser_id else '',
            'is_full': is_full,
            'is_empty': enrolled_count == 0,
            'status': 'empty' if enrolled_count == 0 else ('full' if is_full else 'active'),
        })

    total_sections = len(section_data)
    sections_with_students = sum(1 for s in section_data if s['enrolled_count'] > 0)
    return {
        'sections': section_data,
        'current_sy': current_sy,
        'total_sections': total_sections,
        'sections_with_students': sections_with_students,
        'sections_empty': total_sections - sections_with_students,
        'total_enrolled': sum(s['enrolled_count'] for s in section_data),
        'sections_without_teacher': sum(1 for s in section_data if not s['teachers']),
        'sections_full': sum(1 for s in section_data if s['is_full']),
        'grade_levels': sorted({(s['section'].grade_level.sort_order if s['section'].grade_level_id else 999,
                                 s['section'].grade_level.grade_name if s['section'].grade_level_id else 'No grade level') for s in section_data}),
    }


def detail(school, section):
    """One section's page: its learners in DepEd class list order, its classes with each teacher's load, the teachers
    to choose from, the subjects it does not have yet and the sections a learner can move to."""
    sy = section.school_year
    enrollments = list(
        Enrollment.objects.filter(section=section, school_year=sy)
        .select_related('student').order_by('student__last_name', 'student__first_name')
    )
    assignments = list(
        ClassAssignment.objects.filter(section=section, school_year=sy, is_active=True)
        .select_related('teacher', 'subject').order_by('subject__subject_code')
    )
    options = teacher_options(school, sy)
    load = {o['user_id']: o for o in options}
    for a in assignments:
        a.teacher_load = load.get(a.teacher_id)

    assigned_subject_ids = {a.subject_id for a in assignments}
    active = [e for e in enrollments if e.status in ACTIVE_ENROLLMENT]
    # DepEd class list order: males, then females, each by surname
    enrollments.sort(key=lambda e: (0 if (e.student.sex or '').upper().startswith('M') else 1,
                                    e.student.last_name.casefold(), e.student.first_name.casefold()))
    return {
        'section': section,
        'current_sy': sy,
        'enrollments': enrollments,
        'active_count': len(active),
        'inactive_count': len(enrollments) - len(active),
        'males': sum(1 for e in active if (e.student.sex or '').upper().startswith('M')),
        'females': sum(1 for e in active if (e.student.sex or '').upper().startswith('F')),
        'teacher_count': len({a.teacher_id for a in assignments}),
        'assignments': assignments,
        'teacher_options': options,
        'available_subjects': Subject.objects.filter(school=school, is_active=True)
            .exclude(id__in=assigned_subject_ids).order_by('subject_code'),
        'other_sections': Section.objects.filter(school=school, school_year=sy, is_active=True).select_related('grade_level')
            .exclude(id=section.id).order_by('grade_level__sort_order', 'section_name'),
    }


def school_subject(school, subject_id):
    """A subject of the school, by id (None for anything else)."""
    return Subject.objects.filter(id=subject_id, school=school).first() if subject_id.isdigit() else None


def remove_class(section, assignment_id):
    """Take a class off the section. Returns the class, or None when it is not one of the section's."""
    assignment = ClassAssignment.objects.filter(
        id=assignment_id, section=section, school_year=section.school_year, is_active=True
    ).select_related('subject').first() if assignment_id.isdigit() else None
    if assignment:
        assignment.is_active = False
        assignment.save(update_fields=['is_active', 'updated_at'])
    return assignment


def set_adviser(section, adviser):
    """The section's adviser, or none."""
    section.adviser = adviser
    section.save(update_fields=['adviser'])


def section_enrollment(section, enrollment_id):
    """A learner's enrollment in this section this school year, by id."""
    return Enrollment.objects.filter(
        id=enrollment_id, section=section, school_year=section.school_year
    ).select_related('student').first() if enrollment_id.isdigit() else None


def move_target(school, section, target_id):
    """Another section of the school year that a learner can move to, by id."""
    return Section.objects.filter(
        id=target_id, school=school, school_year=section.school_year
    ).exclude(id=section.id).first() if target_id.isdigit() else None


def move_learner(enrollment, section, target, by):
    """Move the learner from section to target and keep both sections' counts right."""
    enrollment.section = target
    enrollment.updated_by = by
    enrollment.save()
    # Enrollment.save() only refreshes the count of the new section
    Section.objects.filter(id=section.id).update(current_enrollment_count=Enrollment.objects.filter(
        section=section, status__in=ACTIVE_ENROLLMENT).count())


def set_learner_status(enrollment, status, by, reason):
    """Drop a learner ('Dropped') or restore them ('Enrolled'), with the reason in the status history."""
    enrollment.updated_by = by
    enrollment.set_status(status, changed_by=by, reason=reason)
