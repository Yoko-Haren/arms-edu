"""The System Administrator's notification bell (templates/shared/_bell.html): new school requests whose senders have
confirmed their email, sign-in help, and their own notifications, checked every 15 seconds without a reload."""
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from communication.models import ContactRequest, Notification

from .views import is_admin

ICONS = {'MESSAGE_RECEIVED': 'fi-rr-envelope', 'SYSTEM_UPDATE': 'fi-rr-info', 'SYSTEM_MAINTENANCE': 'fi-rr-tools'}


@login_required
@user_passes_test(is_admin, login_url='admin_panel:login')
def updates(request):
    reminders = []
    waiting = ContactRequest.objects.filter(status=ContactRequest.STATUS_NEW).count()
    if waiting:
        reminders.append({'icon': 'fi-rr-envelope', 'url': reverse('admin_panel:request_list') + '?show=new',
                          'title': f'{waiting} request{"s" if waiting != 1 else ""} to answer',
                          'message': 'Confirmed school requests and sign-in help wait on the Requests page.', 'urgent': False})
    notes = []
    for n in Notification.objects.filter(recipient=request.user, is_dismissed=False).order_by('-created_at')[:8]:
        notes.append({'id': n.id, 'title': n.title, 'message': n.message, 'unread': not n.is_read,
                      'url': reverse('admin_panel:open_notification', args=[n.id]) if n.action_url else '',
                      'when': timezone.localtime(n.created_at).strftime('%b %d, %I:%M %p'),
                      'icon': ICONS.get(n.notification_type, 'fi-rr-bell')})
    unread = Notification.objects.filter(recipient=request.user, is_read=False, is_dismissed=False).count()
    response = JsonResponse({'period': '', 'reminders': reminders, 'notifications': notes, 'count': len(reminders) + unread,
                             'csrf': get_token(request)})       # for the bell's buttons: a cached page sets no CSRF cookie
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@user_passes_test(is_admin, login_url='admin_panel:login')
def open_notification(request, notification_id):
    note = get_object_or_404(Notification, id=notification_id, recipient=request.user)
    if not note.is_read:
        note.is_read, note.read_at = True, timezone.now()
        note.save(update_fields=['is_read', 'read_at'])
    if note.action_url and url_has_allowed_host_and_scheme(note.action_url, {request.get_host()}):
        return redirect(note.action_url)
    return redirect('admin_panel:dashboard')


@login_required
@user_passes_test(is_admin, login_url='admin_panel:login')
@require_POST
def read_all(request):
    Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True, read_at=timezone.now())
    return JsonResponse({'ok': True})
