"""Where each role lands after signing in: its portal's dashboard, named by URL name so that accounts imports no portal."""
from django.urls import reverse

DASHBOARDS = {
    'teacher': 'teachers:dashboard',
    'registrar': 'registrars:dashboard',
    'schoolhead': 'heads-ai-dashboard',
    'admin': 'admin_panel:dashboard',
}


def dashboard_url(role):
    """The dashboard address of a role, or '/' for an account without one."""
    name = DASHBOARDS.get(role)
    return reverse(name) if name else '/'
