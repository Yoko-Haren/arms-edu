"""A new account's one-time setup link, sent by email from the Requests page instead of a password.

The link opens accounts/views_account.account_setup, where the person chooses their first password.
"""
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

SETUP_DAYS = max(1, settings.PASSWORD_RESET_TIMEOUT // 86400)


def setup_link(request, user):
    """The absolute one-time link that lets `user` choose their first password. It is Django's password-reset token:
    it stops working once a password is saved (or the account signs in) and after PASSWORD_RESET_TIMEOUT."""
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    return request.build_absolute_uri(reverse('account_setup', args=[uid, default_token_generator.make_token(user)]))
