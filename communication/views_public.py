"""The public endpoint behind the landing page's "Contact us" form and the sign-in help dialog.

A school request is how a school registers for ARMS, so its sender must confirm their email first: ARMS saves the
request as unconfirmed and emails a confirmation link (signed, valid for settings.REQUEST_VERIFY_HOURS hours, usable
once). Only a confirmed request reaches the administrator (config/registration.py confirms it). Sign-in help goes
through at once, since its sender may be locked out.

Each request is saved (administrators see it on the admin portal's Requests page) and emailed to
settings.ARMS_CONTACT_EMAIL with Reply-To set to the sender, so a reply goes straight to them.
Sign-in help from someone with a school account also reaches that school's School Head and the staff
they trusted with the accounts, so the System Administrator is not the only one who can help.
"""
import logging

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core import signing
from django.core.mail import EmailMessage, EmailMultiAlternatives
from django.utils.html import escape
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from core import email_layout as layout

from .forms import ContactRequestForm
from .models import ContactRequest

logger = logging.getLogger(__name__)

LIMIT_PER_HOUR = 5      # messages one device may send in an hour
FAILED = 'Your message could not be sent. Please try again, or email us directly.'


def _wants_json(request):
    return request.headers.get('X-Requested-With') == 'fetch'


def _back(request):
    """Where a browser without JavaScript returns to after posting the form."""
    target = request.POST.get('next') or reverse('home')
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        target = reverse('home')
    return target


def _reply(request, ok, status=200, **data):
    if _wants_json(request):
        return JsonResponse({'ok': ok, **data}, status=status)
    if ok and data.get('verify'):
        messages.success(request, f'Thank you, {data["name"]}. Check {data["email"]}: open the link we sent to confirm your '
                                  'email, and your request reaches us.', extra_tags='contact')
    elif ok:
        messages.success(request, f'Thank you, {data["name"]}. We received your message and will reply to {data["email"]}.',
                         extra_tags='contact')
    else:
        errors = data.get('errors') or {}
        messages.error(request, next(iter(errors.values()))[0] if errors else data.get('error', FAILED), extra_tags='contact')
    return redirect(_back(request))


CONFIRM_SALT = 'arms-school-request'


def confirm_token(contact):
    """The signed token in a school request's confirmation link: the request and the address it was sent to."""
    return signing.dumps({'id': contact.pk, 'email': contact.email.lower()}, salt=CONFIRM_SALT)


def read_confirm_token(token):
    """The (request id, email) of a confirmation token, or raises signing.BadSignature / signing.SignatureExpired."""
    data = signing.loads(token, salt=CONFIRM_SALT, max_age=settings.REQUEST_VERIFY_HOURS * 3600)
    return data['id'], data['email']


def _send_confirmation(contact):
    """Email the sender of a school request the link that confirms their address. Returns whether it was sent."""
    link = layout.site_url(reverse('contact_confirm', args=[confirm_token(contact)]))
    hours = settings.REQUEST_VERIFY_HOURS
    school = contact.school_name or 'your school'
    html = layout.page('Confirm your email', (
        layout.para(f'Hello {escape(contact.name)},')
        + layout.para(f'Thank you for registering <b>{escape(school)}</b> with ARMS. Confirm that this is your email address, '
                      'and your request goes to the ARMS administrator, who sets up your school and replies to you here.')
        + layout.button('Confirm my email', link)
        + layout.para(f'The link works once, for {hours} hours. If the button does not work, open this address:<br>'
                      f'<a href="{escape(link)}" style="color:{layout.BRAND};word-break:break-all;">{escape(link)}</a>', small=True)
        + layout.para('If you did not send this request, ignore this email: nothing happens unless the link is opened.', small=True)
    ), preheader='Confirm your email to send your school request to ARMS')
    text = (f'Hello {contact.name},\n\nThank you for registering {school} with ARMS. Confirm your email address by opening '
            f'this link (it works once, for {hours} hours):\n\n{link}\n\nIf you did not send this request, ignore this '
            'email.\n\nARMS, Academic Records Management System')
    try:
        mail = EmailMultiAlternatives('Confirm your email for ARMS', text, settings.DEFAULT_FROM_EMAIL, [contact.email],
                                      reply_to=[settings.ARMS_CONTACT_EMAIL])
        mail.attach_alternative(html, 'text/html')
        mail.send()
        return True
    except Exception:
        logger.exception('Could not send the confirmation email of contact request %s', contact.pk)
        return False


def notify(contact, request):
    """A confirmed request reaches the administrator: by email, and on the admin portal's bell. Returns whether the email
    was accepted."""
    sent = _notify(contact, request)
    _tell_admins(contact)
    return sent


def _tell_admins(contact):
    """Bell notification for every System Administrator about a new request."""
    try:
        from django.contrib.auth.models import User
        from django.db.models import Q

        from .notify import notify as send
        admins = User.objects.filter(Q(is_superuser=True) | Q(groups__name='Admin') | Q(profile__role='admin'),
                                     is_active=True).distinct()
        school = contact.topic == ContactRequest.TOPIC_SCHOOL
        title = f'New school request: {contact.school_name or contact.name}' if school else f'Sign-in help: {contact.name}'
        message = (f'{contact.name} ({contact.email}) confirmed their email and asked to register {contact.school_name}.'
                   if school else f'{contact.name} ({contact.email}) asked for help signing in.')
        return send(admins, 'MESSAGE_RECEIVED', title[:255], message, action_url=reverse('admin_panel:request_list'))
    except Exception:
        logger.exception('Could not tell the administrators about contact request %s', contact.pk)
        return 0


def _notify(contact, request):
    """Email the request to the ARMS administrator. Returns whether the mail server accepted it."""
    school = contact.topic == ContactRequest.TOPIC_SCHOOL
    subject = f'[ARMS] School request: {contact.school_name}' if school else f'[ARMS] Sign-in help: {contact.name}'
    rows = [
        ('Type', contact.get_topic_display()),
        ('School', contact.school_name),
        ('Name', contact.name),
        ('Position', contact.position),
        ('Email', contact.email),
        ('Phone', contact.phone),
    ]
    body = '\n'.join(
        ['A new message was sent from the ARMS website.', '']
        + [f'{label}: {value}' for label, value in rows if value]
        + ['', 'Message:', contact.message or '(none)', '',
           f'Sent {timezone.localtime(contact.created_at):%B %d, %Y at %I:%M %p}.',
           'Reply to this email to answer them directly.',
           f'All requests: {request.build_absolute_uri(reverse("admin_panel:request_list"))}']
    )
    try:
        EmailMessage(subject, body, settings.DEFAULT_FROM_EMAIL, [settings.ARMS_CONTACT_EMAIL],
                     reply_to=[contact.email]).send()
        return True
    except Exception:
        logger.exception('Could not email contact request %s', contact.pk)
        return False


def _tell_school(contact):
    """Bell notification for the School Head and the account helpers of the school the person belongs to."""
    if contact.topic != ContactRequest.TOPIC_SUPPORT:
        return 0
    try:
        from django.contrib.auth.models import User
        from django.db.models import Q

        from accounts.models import UserProfile
        from .notify import notify

        address = contact.email.strip()
        person = UserProfile.objects.filter(
            Q(user__email__iexact=address) | Q(user__username__iexact=address) | Q(google_email__iexact=address),
            school__isnull=False).select_related('user').first()
        if person is None:
            return 0
        helpers = User.objects.filter(
            Q(profile__role='schoolhead') | Q(profile__can_manage_accounts=True, profile__role__in=['registrar', 'teacher']),
            profile__school_id=person.school_id, is_active=True, profile__is_active=True).exclude(pk=person.user_id)
        said = f': "{contact.message.strip()[:180]}"' if contact.message.strip() else '.'
        return notify(helpers, 'MESSAGE_RECEIVED', f'Sign-in help: {contact.name}'[:255],
                      f'{contact.name} ({address}) asked for help signing in{said} Check that it is really them, then reset '
                      'their password on User Management (Accounts).', action_url=reverse('heads-user-management'))
    except Exception:
        logger.exception('Could not tell the school about contact request %s', contact.pk)
        return 0


@require_POST
def contact_submit(request):
    # The hidden "website" field is invisible to people; bots fill it in. Pretend it worked.
    if request.POST.get('website'):
        return _reply(request, True, name=request.POST.get('name', '').strip()[:120], email=request.POST.get('email', '').strip()[:254])

    ip = request.META.get('REMOTE_ADDR') or None
    limit_key = f'contact-limit:{ip}'
    if cache.get(limit_key, 0) >= LIMIT_PER_HOUR:
        return _reply(request, False, status=429,
                      error='Too many messages were sent from this device. Please try again later, or email us directly.')

    form = ContactRequestForm(request.POST)
    if not form.is_valid():
        return _reply(request, False, status=400, errors={field: [str(e) for e in errs] for field, errs in form.errors.items()})

    contact = form.save(commit=False)
    contact.ip_address = ip
    contact.user_agent = request.META.get('HTTP_USER_AGENT', '')[:255]
    school = contact.topic == ContactRequest.TOPIC_SCHOOL
    if school:
        contact.status = ContactRequest.STATUS_UNVERIFIED
    contact.save()
    if not cache.add(limit_key, 1, 3600):
        cache.incr(limit_key)

    if school:            # a registration: it reaches the administrator once the sender confirms their email
        if not _send_confirmation(contact):
            contact.delete()
            return _reply(request, False, status=502, error='We could not send the confirmation email right now. '
                                                             'Please try again in a moment, or email us directly.')
        return _reply(request, True, name=contact.name, email=contact.email, verify=True)

    contact.email_sent = notify(contact, request)
    contact.save(update_fields=['email_sent'])
    _tell_school(contact)
    return _reply(request, True, name=contact.name, email=contact.email)
