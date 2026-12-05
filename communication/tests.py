"""The public "Contact us" form and the sign-in help dialog (communication/views_public.py): each request is saved and
emailed to settings.ARMS_CONTACT_EMAIL with Reply-To set to the sender (Django's memory outbox here, never a real
mail server). A school request (a school registering) is emailed only after its sender confirms their email through the
link ARMS sends them (config/registration.py); sign-in help from someone with a school account also reaches that
school's School Head."""
import re

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import ActivityLog
from communication.models import ContactRequest, Notification
from demo import fixtures as F

ADMIN_INBOX = 'arms-requests@example.test'


@override_settings(ARMS_CONTACT_EMAIL=ADMIN_INBOX)
class ContactFormTests(TestCase):
    def setUp(self):
        cache.clear()                                       # the per-device hourly limit lives in the cache

    def send(self, **fields):
        return self.client.post(reverse('contact_submit'), fields, headers={'X-Requested-With': 'fetch'})

    def test_a_school_request_waits_for_the_sender_to_confirm_their_email(self):
        response = self.send(topic='school', name='Maria Santos', email='maria@school.example.test',
                             school_name='Sample National High School', position='Principal', message='We would like a demo.')
        self.assertEqual((response.status_code, response.json()['ok'], response.json()['verify']), (200, True, True))
        request = ContactRequest.objects.get(email='maria@school.example.test')
        self.assertEqual(request.status, ContactRequest.STATUS_UNVERIFIED)
        self.assertEqual(len(mail.outbox), 1)                              # only the confirmation, to the sender
        sent = mail.outbox[0]
        self.assertEqual((sent.to, sent.subject), (['maria@school.example.test'], 'Confirm your email for ARMS'))
        html = sent.alternatives[0][0]
        self.assertIn('arms-logo-white.png', html)                          # the branded layout, with the logo
        link = re.search(r'href="https?://[^"/]+(/contact/confirm/[^"]+)"', html).group(1)

        page = self.client.get(link)                                        # the sender opens the link
        self.assertContains(page, 'Email confirmed')
        request.refresh_from_db()
        self.assertEqual(request.status, ContactRequest.STATUS_NEW)
        self.assertTrue(request.email_sent)
        to_admin = mail.outbox[1]
        self.assertEqual((to_admin.to, to_admin.reply_to), ([ADMIN_INBOX], ['maria@school.example.test']))
        self.assertEqual(to_admin.subject, '[ARMS] School request: Sample National High School')
        self.assertIn('We would like a demo.', to_admin.body)
        self.assertTrue(ActivityLog.objects.filter(action_type='REGISTER_SCHOOL', resource_id=str(request.pk)).exists())

        again = self.client.get(link)                                       # the link works once
        self.assertContains(again, 'Already confirmed')
        self.assertEqual(len(mail.outbox), 2)

    def test_a_tampered_confirmation_link_is_refused(self):
        self.send(topic='school', name='Maria Santos', email='maria@school.example.test', school_name='Sample NHS')
        link = re.search(r'(/contact/confirm/[^"]+)"', mail.outbox[0].alternatives[0][0]).group(1)
        page = self.client.get(link[:-3] + 'abc/')
        self.assertContains(page, 'This link is not valid')
        self.assertEqual(ContactRequest.objects.get().status, ContactRequest.STATUS_UNVERIFIED)

    def test_a_form_with_problems_sends_nothing(self):
        response = self.send(topic='school', name='', email='not-an-address')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()['errors']), {'name', 'email', 'school_name'})
        self.assertEqual((len(mail.outbox), ContactRequest.objects.count()), (0, 0))

    def test_a_bot_filling_the_hidden_field_is_ignored(self):
        response = self.send(topic='school', name='Bot', email='bot@example.test', school_name='X', website='http://spam.test')
        self.assertEqual(response.json()['ok'], True)
        self.assertEqual((len(mail.outbox), ContactRequest.objects.count()), (0, 0))

    def test_one_device_may_send_five_an_hour(self):
        for n in range(5):
            self.assertEqual(self.send(topic='school', name=f'Person {n}', email=f'p{n}@example.test', school_name='S').status_code, 200)
        self.assertEqual(self.send(topic='school', name='Person 6', email='p6@example.test', school_name='S').status_code, 429)
        self.assertEqual(len(mail.outbox), 5)

    def test_sign_in_help_also_reaches_the_school_head(self):
        people = F.people(F.QUARTERLY)
        teacher, head = people['subject teacher'], people['head']
        response = self.send(topic='support', name=teacher.get_full_name(), email=teacher.email, message='I forgot my password.')
        self.assertEqual(response.json()['ok'], True)
        self.assertEqual(mail.outbox[0].subject, f'[ARMS] Sign-in help: {teacher.get_full_name()}')
        note = Notification.objects.get(recipient=head, title__startswith='Sign-in help')
        self.assertIn('I forgot my password.', note.message)
        self.assertFalse(Notification.objects.filter(recipient=teacher, title__startswith='Sign-in help').exists())
