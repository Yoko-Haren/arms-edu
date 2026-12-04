"""Teacher: the old My Advisory address.

The section's learners, their grades and each learner's record are on the teacher's home page now (teachers/views.py,
analytics/learners.py).
"""
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import urlencode


@login_required
def advisory(request):
    """My Advisory is the teacher's home page now; old links keep their section and period."""
    query = {k: request.GET[k] for k in ('section', 'period') if request.GET.get(k)}
    return redirect(reverse('teachers:dashboard') + ('?' + urlencode(dict(query, view='advisory')) if query else ''))
