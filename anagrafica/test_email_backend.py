import base64
from unittest.mock import patch

import requests
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMultiAlternatives
from django.test import SimpleTestCase, override_settings

from anagrafica.email_backends import BrevoEmailBackend


@override_settings(
    BREVO_API_KEY="test-api-key",
    DEFAULT_FROM_EMAIL="sender@example.test",
    DEFAULT_FROM_NAME="NPS Apnea",
)
class BrevoEmailBackendTests(SimpleTestCase):
    def make_message(self):
        message = EmailMultiAlternatives(
            subject="Test subject",
            body="Plain text",
            to=["first@example.test", "Second Person <second@example.test>"],
            cc=["copy@example.test"],
            bcc=["hidden@example.test"],
            reply_to=["reply@example.test"],
        )
        message.attach_alternative("<p>HTML body</p>", "text/html")
        message.attach("report.txt", "attachment body", "text/plain")
        return message

    @patch("anagrafica.email_backends.requests.post")
    def test_sends_brevo_payload_on_201(self, post):
        post.return_value.status_code = 201
        message = self.make_message()

        sent = BrevoEmailBackend().send_messages([message])

        self.assertEqual(sent, 1)
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], BrevoEmailBackend.api_url)
        self.assertEqual(kwargs["timeout"], 10)
        self.assertEqual(kwargs["headers"]["api-key"], "test-api-key")
        self.assertEqual(
            kwargs["json"],
            {
                "sender": {"name": "NPS Apnea", "email": "sender@example.test"},
                "to": [
                    {"email": "first@example.test"},
                    {"email": "second@example.test", "name": "Second Person"},
                ],
                "cc": [{"email": "copy@example.test"}],
                "bcc": [{"email": "hidden@example.test"}],
                "replyTo": {"email": "reply@example.test"},
                "subject": "Test subject",
                "textContent": "Plain text",
                "htmlContent": "<p>HTML body</p>",
                "attachment": [
                    {
                        "name": "report.txt",
                        "content": base64.b64encode(
                            b"attachment body"
                        ).decode("ascii"),
                    }
                ],
            },
        )

    @patch("anagrafica.email_backends.requests.post")
    def test_api_error_is_logged_and_silenced_when_requested(self, post):
        post.return_value.status_code = 400
        post.return_value.text = '{"message":"bad test-api-key"}'

        with self.assertLogs("anagrafica.email_backends", level="ERROR") as logs:
            sent = BrevoEmailBackend(fail_silently=True).send_messages(
                [self.make_message()]
            )

        self.assertEqual(sent, 0)
        self.assertIn("HTTP 400", logs.output[0])
        self.assertIn('"message":"bad [REDACTED]"', logs.output[0])
        self.assertNotIn("test-api-key", logs.output[0])

    @patch("anagrafica.email_backends.requests.post")
    def test_api_error_is_logged_and_raised_when_not_silenced(self, post):
        post.return_value.status_code = 400
        post.return_value.text = '{"message":"invalid"}'

        with self.assertLogs("anagrafica.email_backends", level="ERROR"):
            with self.assertRaises(requests.HTTPError) as error:
                BrevoEmailBackend(fail_silently=False).send_messages(
                    [self.make_message()]
                )

        self.assertIn("HTTP 400", str(error.exception))
        self.assertIn("invalid", str(error.exception))

    @override_settings(BREVO_API_KEY="")
    @patch("anagrafica.email_backends.requests.post")
    def test_missing_api_key_raises_without_sending(self, post):
        with self.assertRaisesMessage(ImproperlyConfigured, "BREVO_API_KEY"):
            BrevoEmailBackend(fail_silently=False).send_messages(
                [self.make_message()]
            )

        post.assert_not_called()

    @override_settings(BREVO_API_KEY="")
    @patch("anagrafica.email_backends.requests.post")
    def test_missing_api_key_is_silenced_when_requested(self, post):
        with self.assertLogs("anagrafica.email_backends", level="ERROR"):
            sent = BrevoEmailBackend(fail_silently=True).send_messages(
                [self.make_message()]
            )

        self.assertEqual(sent, 0)
        post.assert_not_called()
