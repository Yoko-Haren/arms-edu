"""The emails that answer a request from the website once a school's accounts are ready.

They are sent from the ARMS mailbox (settings.DEFAULT_FROM_EMAIL, the Gmail account in EMAIL_HOST_USER) with replies
going to settings.ARMS_CONTACT_EMAIL, in the ARMS design (core/email_layout). Each account holder gets their own email
at the account's own address with their username and a temporary password, which they must replace at the first sign-in
and which expires after settings.TEMP_PASSWORD_DAYS days (accounts/services/temporary_passwords). The person who wrote
the request gets only a note that the school is ready, with the account addresses masked and no password, so a request
written under a false name never reaches a School Head's or a registrar's account.
"""
from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.utils.html import escape, linebreaks

from accounts.services import temporary_passwords
from core import email_layout as layout


def email_ready():
    """Whether this server can send real email (Gmail SMTP with an app password), not just print it."""
    return settings.EMAIL_BACKEND.endswith('smtp.EmailBackend')


def _note_html(note):
    return layout.para(linebreaks(escape(note))) if note else ''


def ready_email(*, to_name, school_name, accounts, note='', first_time=True):
    """(subject, text, html) of the note to the person who wrote the request: who got sign-in details, addresses masked."""
    school = (school_name or 'ARMS').rstrip('.')
    subject = f'{school} is ready in ARMS' if first_time else 'Your ARMS sign-in help'
    opening = f'ARMS is ready for {school}.' if first_time else 'We sent the account below new sign-in details.'
    lines = [f'Hello {to_name},', ''] + ([note, ''] if note else [])
    lines.append(f'{opening} Each account holder received an email at their own address with their username and a temporary '
                 'password, which they change at the first sign-in:')
    lines += [f'  {a["role"]}: {a["name"]} ({a["masked"]})' for a in accounts]
    lines += ['', f'The temporary passwords work for {settings.TEMP_PASSWORD_DAYS} days. If an email does not arrive, check the '
              'spam folder, then reply to this email.', '', 'ARMS, Academic Records Management System']
    rows = ''.join(f'<li style="margin:0 0 6px;"><b>{escape(a["role"])}</b>: {escape(a["name"])} '
                   f'<span style="color:{layout.MUTED};">({escape(a["masked"])})</span></li>' for a in accounts)
    body = (layout.para(f'Hello {escape(to_name)},') + _note_html(note)
            + layout.para(f'{escape(opening)} Each account holder received an email at their own address with their username '
                          'and a temporary password, which they change at the first sign-in:')
            + f'<ul style="font-size:14px;line-height:1.6;padding-left:20px;margin:0 0 16px;">{rows}</ul>'
            + layout.para(f'The temporary passwords work for {settings.TEMP_PASSWORD_DAYS} days. If an email does not arrive, '
                          'check the spam folder, then reply to this email.', small=True)
            + (layout.para('Next, the School Head starts the school year, and the registrar enrolls the learners from SF1 '
                           'and adds the teachers.', small=True) if first_time else ''))
    return subject, '\n'.join(lines), layout.page(f'{school} is ready' if first_time else 'Sign-in help', body)


def _message(to, subject, text, html, connection):
    message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [to], reply_to=[settings.ARMS_CONTACT_EMAIL],
                                     connection=connection)
    message.attach_alternative(html, 'text/html')
    return message


def send_account_emails(*, accounts, requester, school_name, note='', first_time=True):
    """Email every account its username and temporary password, and the requester the masked note, over one connection.
    accounts: [{'user', 'password', 'email', 'name', 'role', 'masked'}]; requester: (email, name) or None. Raises when the
    mail server refuses, so the caller can undo the new passwords."""
    connection = get_connection(fail_silently=False)
    messages = []
    for a in accounts:
        issued = temporary_passwords.record(a['user'], a['email'])
        messages.append(_message(a['email'], *temporary_passwords.message(a['user'], a['password'], reset=not first_time,
                                                                            expires=issued.expires_at), connection))
    if requester and requester[0].lower() not in {a['email'].lower() for a in accounts}:
        messages.append(_message(requester[0], *ready_email(to_name=requester[1], school_name=school_name, accounts=accounts,
                                                            note=note, first_time=first_time), connection))
    connection.send_messages(messages)
    return len(messages)
