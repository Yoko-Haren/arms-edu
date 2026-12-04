"""The registrar's work apart from the pages. The views (registrars/views.py) read the request, call these and render.

- dashboard: what needs the registrar now and where the grading period stands.
- class_lists: a subject class list (CSV): read, preview, import.
- sections: the section list, and what the registrar changes in a section (classes, adviser, learners).
- staff: teacher accounts and teaching loads, one at a time or from a teacher list (teacher_import reads the file).
- grade_validation: where each class's grades stand in a period; validate, return, remind, lock and unlock.

Audit log entries and the messages on the page stay in the views: they belong to the request.
"""

ACTIVE_ENROLLMENT = ['Enrolled', 'Transferred_In']
