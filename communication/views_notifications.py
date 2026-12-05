"""Notifications any signed-in user can act on from their bell, whatever their portal (static/shared/js/notify-live.js)."""
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Notification


@login_required
@require_POST
def toggle(request, notification_id):
    """Mark one of the user's own notifications read, or unread again."""
    note = get_object_or_404(Notification, id=notification_id, recipient=request.user)
    note.is_read = not note.is_read
    note.read_at = timezone.now() if note.is_read else None
    note.save(update_fields=['is_read', 'read_at'])
    unread = Notification.objects.filter(recipient=request.user, is_read=False, is_dismissed=False).count()
    return JsonResponse({'ok': True, 'unread': not note.is_read, 'unread_count': unread})
