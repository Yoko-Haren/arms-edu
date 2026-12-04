"""Learners' records and recommendations as a page to print or save as PDF (templates/shared/learner_records_print.html).

Both portals print it: the teacher (teachers/views.py: one learner, or every learner of the table) and the School Head
(heads/views_learners.learner_print). It lives here so neither portal imports the other's views.
"""
from django.shortcuts import render
from django.utils import timezone

from core import grading_policy as policy


def print_page(request, *, school, sy, shown, records, scope_name, one, by_role):
    """The print page for `records` (analytics/learners.record dicts) in the period view `shown`."""
    return render(request, 'shared/learner_records_print.html', {
        'school': school, 'sy': sy, 'period_name': shown.label, 'records': records, 'scope_name': scope_name, 'one': one,
        'by': request.user.get_full_name() or request.user.username, 'by_role': by_role,
        'levels': policy.levels(), 'printed': timezone.localtime(), 'ai': sum(r.get('ai', 0) for r in records),
    })
