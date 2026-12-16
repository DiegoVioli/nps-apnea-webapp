import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from anagrafica.models import Socio


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="nps@example.test",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class CambioEmailSocioTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="socio.profilo",
            email="attuale@example.test",
            password="PasswordAttuale123!",
        )
        self.socio = Socio.objects.create(
            user=self.user,
            codice_fiscale="PROFILOEMAIL0001",
            data_nascita=timezone.localdate() - timedelta(days=30 * 365),
        )
        self.client.force_login(self.user)
        mail.outbox.clear()

    def richiedi_cambio(self, email="nuova@example.test", password=None):
        return self.client.post(
            reverse("profilo"),
            {
                "nuova_email": email,
                "password_attuale": password or "PasswordAttuale123!",
            },
        )

    def link_conferma(self):
        match = re.search(
            r"/profilo/email/conferma/([^/\s]+)/",
            mail.outbox[0].body,
        )
        self.assertIsNotNone(match)
        return reverse(
            "conferma_cambio_email",
            kwargs={"token": match.group(1)},
        )

    def test_profile_shows_the_current_email_and_change_form(self):
        response = self.client.get(reverse("profilo"))

        self.assertContains(response, "attuale@example.test")
        self.assertContains(response, "Nuova email")
        self.assertContains(response, "Password attuale")
        self.assertContains(response, 'autocomplete="off"')
        self.assertContains(response, 'autocomplete="email"')
        self.assertContains(response, 'autocomplete="current-password"')

    def test_email_is_updated_only_after_confirmation(self):
        response = self.richiedi_cambio()

        self.assertRedirects(response, reverse("profilo"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "attuale@example.test")
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[0].to, ["nuova@example.test"])
        self.assertEqual(mail.outbox[1].to, ["attuale@example.test"])
        self.assertIn("Se non sei tu, contatta la segreteria", mail.outbox[1].body)

        response = self.client.get(self.link_conferma())

        self.assertContains(response, "Email aggiornata")
        self.user.refresh_from_db()
        self.socio.refresh_from_db()
        self.assertEqual(self.user.email, "nuova@example.test")
        self.assertIsNotNone(self.socio.email_modificata_il)

    def test_change_confirmation_email_has_html_button_with_full_link(self):
        self.richiedi_cambio()
        email = mail.outbox[0]
        match = re.search(r"https?://[^\s]+", email.body)

        self.assertIsNotNone(match)
        self.assertEqual(len(email.alternatives), 1)
        html_body, mimetype = email.alternatives[0]
        self.assertEqual(mimetype, "text/html")
        self.assertIn("Conferma cambio email", html_body)
        self.assertIn(f'href="{match.group(0)}"', html_body)
        self.assertIn(f"\n{match.group(0)}\n", email.body)

    def test_confirmation_link_cannot_be_reused(self):
        self.richiedi_cambio()
        link = self.link_conferma()

        self.client.get(link)
        response = self.client.get(link)

        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            "già stato utilizzato",
            status_code=400,
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "nuova@example.test")

    def test_expired_confirmation_link_is_rejected(self):
        self.richiedi_cambio()
        link = self.link_conferma()

        with patch("anagrafica.views.EMAIL_CHANGE_TOKEN_MAX_AGE", -1):
            response = self.client.get(link)

        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.socio.refresh_from_db()
        self.assertEqual(self.user.email, "attuale@example.test")
        self.assertIsNone(self.socio.email_modificata_il)

    def test_duplicate_socio_email_is_rejected_without_disclosing_identity(self):
        altro_user = User.objects.create_user(
            username="altro.socio",
            email="gia.usata@example.test",
            password="PasswordAltra123!",
        )
        Socio.objects.create(
            user=altro_user,
            codice_fiscale="ALTROEMAIL000001",
            data_nascita=timezone.localdate() - timedelta(days=25 * 365),
        )

        response = self.richiedi_cambio(email="gia.usata@example.test")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "già utilizzata da un altro socio")
        self.assertNotContains(response, "altro.socio")
        self.assertEqual(len(mail.outbox), 0)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "attuale@example.test")

    def test_current_password_is_required(self):
        response = self.richiedi_cambio(password="PasswordErrata123!")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "La password attuale non è corretta.")
        self.assertEqual(len(mail.outbox), 0)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "attuale@example.test")
