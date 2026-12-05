"""Temporary passwords for accounts that someone else creates or resets (an administrator, a registrar, a School Head).

ARMS makes the password, emails it to the account's own address in the ARMS design, and records when it was issued
(an EmailCode with purpose 'temp_password' and no code). The owner must replace it at the first sign-in
(UserProfile.must_change_password, enforced by accounts.middleware), and it stops working after
settings.TEMP_PASSWORD_DAYS days: a sign-in with an expired temporary password is refused, and the owner uses Forgot
password instead. Once the owner sets their own password, the temporary one is retired.

The password itself is never stored apart from the account's normal password hash.
"""
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone
from django.utils.html import escape

from core import email_layout as layout

from ..models import EmailCode

logger = logging.getLogger(__name__)
PURPOSE = 'temp_password'
ROLES = {'schoolhead': 'School Head', 'registrar': 'Registrar', 'teacher': 'Teacher', 'admin': 'System Administrator'}
_UPPER, _LOWER, _DIGITS = 'ABCDEFGHJKLMNPQRSTUVWXYZ', 'abcdefghijkmnpqrstuvwxyz', '23456789'


def generate():
    """A secure, readable temporary password such as 'Kpmw-4827-Tzhr' (about 60 bits of randomness)."""
    pick = secrets.choice
    word = lambda: pick(_UPPER) + ''.join(pick(_LOWER) for _ in range(3))  # noqa: E731
    return f'{word()}-{"".join(pick(_DIGITS) for _ in range(4))}-{word()}'


def email_ready():
    """Whether this server sends real email (Gmail SMTP), not just prints it."""
    return settings.EMAIL_BACKEND.endswith('smtp.EmailBackend')


def record(user, address):
    """Note that the account was given a temporary password now; it expires in TEMP_PASSWORD_DAYS days."""
    now = timezone.now()
    EmailCode.objects.filter(user=user, purpose=PURPOSE, used_at__isnull=True).update(used_at=now)   # an older one stops
    return EmailCode.objects.create(user=user, purpose=PURPOSE, sent_to=address or '', code_hash='',
                                    expires_at=now + timedelta(days=settings.TEMP_PASSWORD_DAYS))


def message(user, password, *, reset=False, expires=None):
    """(subject, text, html) of the email that carries a temporary password."""
    profile = getattr(user, 'profile', None)
    role = ROLES.get(getattr(profile, 'role', ''), 'user')
    school = getattr(getattr(profile, 'school', None), 'school_name', '') or 'ARMS'
    name = user.first_name or user.get_full_name() or user.username
    when = timezone.localtime(expires).strftime('%B %d, %Y') if expires else f'{settings.TEMP_PASSWORD_DAYS} days from now'
    signin = layout.site_url('/accounts/signin/')
    if reset:
        subject = 'Your new ARMS temporary password'
        lead = f'A new temporary password was set for your ARMS account at {escape(school)}. Your old password no longer works.'
    else:
        subject = f'Your ARMS account for {school}'
        lead = f'Your ARMS account at {escape(school)} is ready. You are its <b>{escape(role)}</b>.'
    html = layout.page('Your ARMS sign-in' if not reset else 'Your new temporary password', (
        layout.para(f'Hello {escape(name)},')
        + layout.para(lead)
        + layout.facts([('Username', f'<b style="color:{layout.BRAND};">{escape(user.username)}</b>'),
                        ('Temporary password', f'<b style="font-family:Consolas,monospace;font-size:17px;letter-spacing:1px;">{escape(password)}</b>'),
                        ('Works until', escape(when))])
        + layout.steps([f'Open <a href="{escape(signin)}" style="color:{layout.BRAND};">{escape(signin)}</a>.',
                        'Sign in with the username and the temporary password above.',
                        'Choose your own password. ARMS asks for it before anything else, and the temporary one stops working.'])
        + layout.button('Sign in to ARMS', signin)
        + layout.para(f'The temporary password works until you change it, and for {settings.TEMP_PASSWORD_DAYS} days at '
                      'most. If it has expired, use "Forgot password" on the sign-in page. If you did not expect this email, '
                      'reply to tell us.', small=True)
    ), preheader='Your username and temporary password for ARMS')
    text = '\n'.join([
        f'Hello {name},', '',
        (f'A new temporary password was set for your ARMS account at {school}.' if reset
         else f'Your ARMS account at {school} is ready. You are its {role}.'), '',
        f'Username: {user.username}', f'Temporary password: {password}', f'Works until: {when}', '',
        f'1. Open {signin}', '2. Sign in with the username and temporary password.',
        '3. Choose your own password (ARMS asks before anything else).', '',
        'If the temporary password has expired, use "Forgot password" on the sign-in page.', '',
        'ARMS, Academic Records Management System'])
    return subject, text, html


def deliver(user, password, *, reset=False):
    """Record a temporary password the account was just given, and email it to the account's address.
    Returns the address it was sent to, or '' when it could not be emailed (no address, or no mail server): the
    person who made the account then passes it on from the one-time sign-in card. Never raises."""
    address = (user.email or '').strip()
    try:
        issued = record(user, address)
    except Exception:
        logger.exception('Could not record the temporary password of %s', user.pk)
        return ''
    if not address:
        return ''
    subject, text, html = message(user, password, reset=reset, expires=issued.expires_at)
    try:
        mail = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [address],
                                      reply_to=[settings.ARMS_CONTACT_EMAIL])
        mail.attach_alternative(html, 'text/html')
        mail.send()
    except Exception:
        logger.exception('Could not email the temporary password of %s', user.pk)
        return ''
    return address if email_ready() else ''


def current(user):
    """The open temporary-password record of an account, or None."""
    return EmailCode.objects.filter(user=user, purpose=PURPOSE, used_at__isnull=True).order_by('-created_at').first()


def expired(user):
    """Whether the account's temporary password has run out (only while it still has to be changed)."""
    profile = getattr(user, 'profile', None)
    if not profile or not profile.must_change_password:
        return False
    latest = current(user)
    return latest is not None and timezone.now() >= latest.expires_at


def retire(user):
    """The owner set their own password: the temporary one is done."""
    EmailCode.objects.filter(user=user, purpose=PURPOSE, used_at__isnull=True).update(used_at=timezone.now())
