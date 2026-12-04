"""Google Sign-In (accounts/services/google_oauth.py): the authorisation URL and the callback's checks, with Google's
token endpoint mocked (no database and no network needed). One-time codes by email (accounts/services/email_codes.py),
sent to Django's memory outbox."""
import base64
import json
import time
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import re

import requests
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from accounts.models import EmailCode
from accounts.services import email_codes
from accounts.services import google_oauth as G

CLIENT = 'arms-test.apps.googleusercontent.com'


def id_token(**claims):
    """An ID token as Google's token endpoint returns it: header.payload.signature, base64url without padding."""
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')
    return f'eyJhbGciOiJSUzI1NiJ9.{payload}.signature'


def google_answers(status=200, **body):
    answer = mock.Mock(status_code=status)
    answer.json.return_value = body
    return mock.patch.object(G.requests, 'post', return_value=answer)


@override_settings(GOOGLE_CLIENT_ID=CLIENT, GOOGLE_CLIENT_SECRET='test-secret', GOOGLE_REDIRECT_URI='')
class GoogleSignInTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def start(self, intent='login', login_hint=''):
        request = self.factory.get('/accounts/google/')
        request.session = {}
        url = G.authorization_url(request, intent, login_hint=login_hint)
        return request.session, url

    def callback(self, session, **params):
        request = self.factory.get('/accounts/google/callback/', params)
        request.session = session
        return request

    def claims(self, saved, **changes):
        return {'iss': 'https://accounts.google.com', 'aud': CLIENT, 'exp': time.time() + 300, 'nonce': saved['nonce'],
                'sub': '1234567890', 'email': 'Teacher@Example.com', 'email_verified': True, 'name': 'A Teacher', **changes}

    def test_authorization_url(self):
        session, url = self.start('bind', login_hint='teacher@example.com')
        parts = urlsplit(url)
        self.assertEqual(f'{parts.scheme}://{parts.netloc}{parts.path}', G.AUTH_URL)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        saved = session[G.SESSION_KEY]
        self.assertEqual(query, {
            'client_id': CLIENT, 'redirect_uri': 'http://testserver/accounts/google/callback/', 'response_type': 'code',
            'scope': 'openid email profile', 'state': saved['state'], 'nonce': saved['nonce'], 'prompt': 'select_account',
            'login_hint': 'teacher@example.com'})
        self.assertEqual(saved['intent'], 'bind')

    def test_each_start_has_its_own_state_and_nonce(self):
        first, _ = self.start()
        second, _ = self.start()
        self.assertNotEqual(first[G.SESSION_KEY]['state'], second[G.SESSION_KEY]['state'])
        self.assertNotEqual(first[G.SESSION_KEY]['nonce'], second[G.SESSION_KEY]['nonce'])

    @override_settings(GOOGLE_REDIRECT_URI='https://arms.example.test/accounts/google/callback/')
    def test_a_configured_redirect_uri_wins(self):
        _, url = self.start()
        self.assertEqual(parse_qs(urlsplit(url).query)['redirect_uri'], ['https://arms.example.test/accounts/google/callback/'])

    def test_a_good_callback_gives_the_identity(self):
        session, _ = self.start()
        saved = session[G.SESSION_KEY]
        with google_answers(id_token=id_token(**self.claims(saved))) as post:
            intent, identity = G.complete(self.callback(session, state=saved['state'], code='auth-code'))
        self.assertEqual(intent, 'login')
        self.assertEqual(identity, {'sub': '1234567890', 'email': 'teacher@example.com', 'name': 'A Teacher'})
        self.assertNotIn(G.SESSION_KEY, session)                         # one use only
        sent = post.call_args.kwargs['data']
        self.assertEqual((post.call_args.args[0], sent['code'], sent['client_secret'], sent['grant_type']),
                         (G.TOKEN_URL, 'auth-code', 'test-secret', 'authorization_code'))

    def test_a_wrong_state_is_refused_before_asking_google(self):
        session, _ = self.start()
        with google_answers() as post, self.assertRaisesMessage(G.GoogleError, 'expired'):
            G.complete(self.callback(session, state='someone-elses-state', code='auth-code'))
        post.assert_not_called()

    def test_no_session_is_refused(self):
        with google_answers() as post, self.assertRaisesMessage(G.GoogleError, 'expired'):
            G.complete(self.callback({}, state='x', code='auth-code'))
        post.assert_not_called()

    def test_cancelled_at_google(self):
        session, _ = self.start()
        with self.assertRaisesMessage(G.GoogleError, 'cancelled'):
            G.complete(self.callback(session, error='access_denied', state=session[G.SESSION_KEY]['state']))

    def test_no_code(self):
        session, _ = self.start()
        with self.assertRaisesMessage(G.GoogleError, 'did not return a sign-in code'):
            G.complete(self.callback(session, state=session[G.SESSION_KEY]['state']))

    def test_claims_that_do_not_check_out(self):
        bad = {'another issuer': {'iss': 'https://evil.example'}, 'another app': {'aud': 'other-client'},
               'expired': {'exp': time.time() - 1}, 'another nonce': {'nonce': 'replayed'}, 'no subject': {'sub': ''}}
        for why, change in bad.items():
            session, _ = self.start()
            saved = session[G.SESSION_KEY]
            with self.subTest(why), google_answers(id_token=id_token(**self.claims(saved, **change))), \
                    self.assertRaisesMessage(G.GoogleError, 'could not be verified'):
                G.complete(self.callback(session, state=saved['state'], code='auth-code'))

    def test_an_unverified_email_is_refused(self):
        session, _ = self.start()
        saved = session[G.SESSION_KEY]
        with google_answers(id_token=id_token(**self.claims(saved, email_verified=False))), \
                self.assertRaisesMessage(G.GoogleError, 'no verified email'):
            G.complete(self.callback(session, state=saved['state'], code='auth-code'))

    def test_google_unreachable_or_refusing(self):
        session, _ = self.start()
        with mock.patch.object(G.requests, 'post', side_effect=requests.ConnectionError), \
                self.assertLogs(G.logger, 'ERROR'), self.assertRaisesMessage(G.GoogleError, 'Could not reach Google'):
            G.complete(self.callback(session, state=session[G.SESSION_KEY]['state'], code='auth-code'))
        session, _ = self.start()
        with google_answers(status=400, error='invalid_grant'), self.assertLogs(G.logger, 'ERROR'), \
                self.assertRaisesMessage(G.GoogleError, 'rejected'):
            G.complete(self.callback(session, state=session[G.SESSION_KEY]['state'], code='auth-code'))

    def test_an_unreadable_token(self):
        session, _ = self.start()
        with google_answers(id_token='not-a-token'), self.assertRaisesMessage(G.GoogleError, 'unreadable'):
            G.complete(self.callback(session, state=session[G.SESSION_KEY]['state'], code='auth-code'))


class EmailCodeTests(TestCase):
    TO = 'learner.parent@example.test'

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user('code-test', email='code-test@example.test', first_name='Ana')

    def emailed_code(self, index=-1):
        return re.search(r'\b(\d{6})\b', mail.outbox[index].body).group(1)

    def test_the_code_is_emailed_and_works_once(self):
        email_codes.issue_code(self.user, 'password_reset', self.TO)
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual((sent.to, sent.subject), ([self.TO], email_codes.SUBJECTS['password_reset']))
        self.assertIn('Hi Ana,', sent.body)
        code = self.emailed_code()
        self.assertIn(code, sent.alternatives[0][0])                   # the HTML part shows the same code
        self.assertNotIn(code, EmailCode.objects.get(user=self.user).code_hash)      # only its hash is kept
        record = email_codes.verify_code(self.user, 'password_reset', code)
        self.assertIsNotNone(record.used_at)
        with self.assertRaises(email_codes.CodeError):
            email_codes.verify_code(self.user, 'password_reset', code)

    def test_a_wrong_code_counts_an_attempt(self):
        email_codes.issue_code(self.user, 'change_email', self.TO)
        wrong = f'{(int(self.emailed_code()) + 1) % 10 ** 6:06d}'
        with self.assertRaisesMessage(email_codes.CodeError, 'That code is not correct.'):
            email_codes.verify_code(self.user, 'change_email', wrong)
        self.assertEqual(email_codes.latest_code(self.user, 'change_email').attempts, 1)
        email_codes.verify_code(self.user, 'change_email', self.emailed_code())

    def test_a_new_code_replaces_the_one_before(self):
        email_codes.issue_code(self.user, 'bind_google', self.TO)
        first = self.emailed_code()
        email_codes.issue_code(self.user, 'bind_google', self.TO)
        second = self.emailed_code()
        if first != second:
            with self.assertRaises(email_codes.CodeError):
                email_codes.verify_code(self.user, 'bind_google', first)
        email_codes.verify_code(self.user, 'bind_google', second)

    def test_codes_are_limited_per_window(self):
        for _ in range(email_codes.MAX_CODES_PER_WINDOW):
            email_codes.issue_code(self.user, 'password_reset', self.TO)
        with self.assertRaisesMessage(email_codes.CodeError, 'Too many codes were requested.'):
            email_codes.issue_code(self.user, 'password_reset', self.TO)
        self.assertEqual(len(mail.outbox), email_codes.MAX_CODES_PER_WINDOW)
