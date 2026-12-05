"""The capstone's required features, end to end on the test database:

- accounts someone else creates get a temporary password by email (branded, with the logo), must change it at the first
  sign-in, cannot use the portal before that, and cannot sign in with it once it has expired;
- notifications can be marked read and unread, the administrator has a bell, and the daily reminder job (Vercel Cron)
  sends deadline reminders only when called with the CRON_SECRET, and writes its run to the audit trail;
- the audit trail is append-only.
Emails go to Django's memory outbox, never a real mail server.
"""
import re
from datetime import timedelta

from django.core import mail
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import EmailCode, UserProfile
from accounts.services import temporary_passwords
from audit.models import ActivityLog
from communication.models import Notification
from demo import fixtures as F


def temp_password_in(message):
    return re.search(r'Temporary password: (\S+)', message.body).group(1)


@override_settings(GOOGLE_BINDING_REQUIRED=False)
class TemporaryPasswordTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.people = F.people(F.TERMS)

    def setUp(self):
        cache.clear()

    def create_teacher(self, email='new.teacher@example.test'):
        self.client.force_login(self.people['registrar'])
        self.client.post(reverse('registrars:teacher_create'), {'first_name': 'Nina', 'last_name': 'Reyes', 'email': email,
                                                                'designation': 'Teacher'})
        self.client.logout()
        return UserProfile.objects.get(user__username=email)

    def test_a_new_account_gets_its_temporary_password_by_email(self):
        profile = self.create_teacher()
        self.assertTrue(profile.must_change_password)
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ['new.teacher@example.test'])
        self.assertIn('Your ARMS account', sent.subject)
        html = sent.alternatives[0][0]
        self.assertIn('arms-logo-white.png', html)
        self.assertIn('new.teacher@example.test', html)
        password = temp_password_in(sent)
        self.assertTrue(profile.user.check_password(password))
        record = EmailCode.objects.get(user=profile.user, purpose='temp_password')
        self.assertAlmostEqual((record.expires_at - record.created_at).days, 7, delta=1)

    def test_the_first_sign_in_must_change_it_before_anything_else(self):
        profile = self.create_teacher()
        password = temp_password_in(mail.outbox[0])
        response = self.client.post(reverse('signin'), {'username': profile.user.username, 'password': password})
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(self.client.get('/teachers/'), reverse('password_change_required'), fetch_redirect_response=False)
        response = self.client.post(reverse('password_change_required'),
                                    {'new_password': 'A-much-better-pass-42', 'confirm_password': 'A-much-better-pass-42'})
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertFalse(profile.must_change_password)
        self.assertIsNotNone(EmailCode.objects.get(user=profile.user, purpose='temp_password').used_at)   # retired
        self.assertFalse(profile.user.__class__.objects.get(pk=profile.user.pk).check_password(password))
        self.assertEqual(self.client.get('/teachers/').status_code, 200)

    def test_an_expired_temporary_password_is_refused(self):
        profile = self.create_teacher()
        password = temp_password_in(mail.outbox[0])
        EmailCode.objects.filter(user=profile.user, purpose='temp_password').update(
            expires_at=timezone.now() - timedelta(minutes=1))
        response = self.client.post(reverse('signin'), {'username': profile.user.username, 'password': password})
        self.assertContains(response, 'temporary password has expired')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_a_reset_by_the_registrar_is_emailed_too(self):
        teacher = self.people['adviser']
        self.client.force_login(self.people['registrar'])
        self.client.post(reverse('registrars:teacher_reset_password', args=[teacher.profile.id]))
        self.assertEqual(mail.outbox[-1].to, [teacher.email])
        self.assertIn('new ARMS temporary password', mail.outbox[-1].subject)
        self.assertTrue(teacher.__class__.objects.get(pk=teacher.pk).check_password(temp_password_in(mail.outbox[-1])))

    def test_a_password_reset_code_email_is_branded(self):
        self.client.post(reverse('password_reset'), {'email': self.people['adviser'].email})
        self.assertEqual(mail.outbox[-1].subject, 'Your ARMS password reset code')
        html = mail.outbox[-1].alternatives[0][0]
        self.assertIn('arms-logo-white.png', html)
        self.assertIn('expires in', html)

    def test_the_generator_makes_strong_unique_passwords(self):
        made = {temporary_passwords.generate() for _ in range(200)}
        self.assertEqual(len(made), 200)
        self.assertTrue(all(re.fullmatch(r'[A-Z][a-z]{3}-\d{4}-[A-Z][a-z]{3}', p) for p in made))


@override_settings(GOOGLE_BINDING_REQUIRED=False, CRON_SECRET='test-cron-secret')
class NotificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.people = F.people(F.TERMS)
        cls.admin = F.make_admin()

    def setUp(self):
        cache.clear()

    def test_a_notification_can_be_marked_read_and_unread(self):
        teacher = self.people['adviser']
        note = Notification.objects.create(recipient=teacher, notification_type='SYSTEM_UPDATE', title='Hello', message='Test')
        self.client.force_login(teacher)
        url = reverse('notification_toggle', args=[note.id])
        self.assertEqual(self.client.post(url).json()['unread'], False)
        self.assertEqual(self.client.post(url).json()['unread'], True)
        note.refresh_from_db()
        self.assertFalse(note.is_read)

    def test_the_bell_hands_out_a_fresh_csrf_token(self):
        # a cached page sets no CSRF cookie, so the bell's buttons take the token its check returns
        self.client.force_login(self.people['adviser'])
        data = self.client.get(reverse('teachers:updates')).json()
        self.assertTrue(data['csrf'])
        self.assertIn('csrftoken', self.client.cookies)

    def test_nobody_toggles_someone_elses_notification(self):
        note = Notification.objects.create(recipient=self.people['head'], notification_type='SYSTEM_UPDATE', title='x', message='y')
        self.client.force_login(self.people['adviser'])
        self.assertEqual(self.client.post(reverse('notification_toggle', args=[note.id])).status_code, 404)

    def test_the_administrator_has_a_bell(self):
        Notification.objects.create(recipient=self.admin, notification_type='MESSAGE_RECEIVED', title='New school request: X',
                                    message='m', action_url=reverse('admin_panel:request_list'))
        self.client.force_login(self.admin)
        data = self.client.get(reverse('admin_panel:updates')).json()
        self.assertEqual(data['notifications'][0]['title'], 'New school request: X')
        self.assertGreaterEqual(data['count'], 1)
        self.assertContains(self.client.get(reverse('admin_panel:dashboard')), 'data-portal-bell')

    def test_the_reminder_job_needs_the_cron_secret(self):
        self.assertEqual(self.client.get(reverse('cron_reminders')).status_code, 403)
        self.assertEqual(self.client.get(reverse('cron_reminders'), headers={'Authorization': 'Bearer wrong'}).status_code, 403)

    def test_the_reminder_job_reminds_teachers_before_the_deadline(self):
        sy = F.current_year(F.TERMS)
        from core import periods as P
        current = P.current(F.periods(sy))
        type(current).objects.filter(pk=current.pk).update(grade_encoding_deadline=timezone.now() + timedelta(days=2),
                                                         is_grades_locked=False)
        before = ActivityLog.objects.count()
        response = self.client.get(reverse('cron_reminders'), headers={'Authorization': 'Bearer test-cron-secret'})
        self.assertEqual(response.status_code, 200)
        sent = response.json()
        notes = Notification.objects.filter(notification_type='GRADE_DEADLINE_REMINDER', title__startswith='Deadline:')
        self.assertEqual(notes.count(), sent['teachers'] + sent['registrars'])
        if sent['teachers']:
            self.assertIn('are due in 2 days', notes.first().title)
        self.assertEqual(ActivityLog.objects.filter(action_type='SEND_REMINDERS').count(), 1)
        self.assertGreater(ActivityLog.objects.count(), before)
        again = self.client.get(reverse('cron_reminders'), headers={'Authorization': 'Bearer test-cron-secret'}).json()
        self.assertEqual(again['teachers'] + again['registrars'], 0)            # once a day per person


class AppendOnlyTrailTests(TestCase):
    def test_entries_cannot_be_changed_or_deleted(self):
        entry = ActivityLog.objects.create(action_type='TEST', resource_type='Test', details_json={'a': 1}, ip_address='127.0.0.1')
        with self.assertRaises(PermissionDenied):
            entry.save()
        with self.assertRaises(PermissionDenied):
            entry.delete()
        with self.assertRaises(PermissionDenied):
            ActivityLog.objects.filter(pk=entry.pk).update(action_type='CHANGED')
        with self.assertRaises(PermissionDenied):
            ActivityLog.objects.filter(pk=entry.pk).delete()
