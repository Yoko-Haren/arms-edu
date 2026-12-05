"""A school's registration with ARMS: the sender of a school request confirms their email by opening the link ARMS
emailed them (communication/views_public.py). Confirming sends the request to the administrator (email and bell) and
writes the registration to the audit trail. The link is signed, works for settings.REQUEST_VERIFY_HOURS hours and only
once: after the request is confirmed, the same link says so instead of confirming it again.

It lives in config because it joins two apps of the same layer, communication and audit (scripts/check_layers.py).
"""
from django.conf import settings
from django.core import signing
from django.shortcuts import render
from django.utils import timezone

from audit import trail
from communication import views_public
from communication.models import ContactRequest
from core.net import client_ip


def contact_confirm(request, token):
    contact, state = None, 'invalid'
    try:
        pk, email = views_public.read_confirm_token(token)
    except signing.SignatureExpired:
        state = 'expired'
    except signing.BadSignature:
        state = 'invalid'
    else:
        contact = ContactRequest.objects.filter(pk=pk, email__iexact=email).first()
        if contact is None:
            state = 'invalid'
        elif contact.status != ContactRequest.STATUS_UNVERIFIED:
            state = 'used'
        else:
            contact.status = ContactRequest.STATUS_NEW
            contact.save(update_fields=['status'])
            contact.email_sent = views_public.notify(contact, request)
            contact.save(update_fields=['email_sent'])
            trail.write([{
                'user_id': None, 'user_name': contact.name[:150], 'user_role': 'public', 'action_type': 'REGISTER_SCHOOL',
                'resource_type': 'ContactRequest', 'resource_id': str(contact.pk), 'affected_student_id': None,
                'details': {'description': f'{contact.name} confirmed their email ({contact.email}) and registered '
                                           f'{contact.school_name or "a school"}', 'status': 'Email confirmed',
                            'confirmed_at': timezone.now().isoformat()},
                'ip_address': client_ip(request) or '0.0.0.0', 'user_agent': request.META.get('HTTP_USER_AGENT', '')[:500],
            }])
            state = 'confirmed'
    return render(request, 'accounts/request_confirmed.html', {'state': state, 'contact': contact,
                                                                'hours': settings.REQUEST_VERIFY_HOURS})
