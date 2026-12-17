from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Corso, EdizioneCorso


class BaseTemplateSmokeTests(TestCase):
    def test_public_pages_render_the_shared_header_and_footer(self):
        for url_name in ("homepage", "login", "registrazione", "password_reset"):
            with self.subTest(page=url_name):
                response = self.client.get(reverse(url_name))

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'class="topbar site-header"')
                self.assertContains(response, 'class="site-footer"')
                self.assertContains(response, "NPS Apnea")
                self.assertContains(response, "Accedi")
                self.assertContains(response, "Diventa socio")
                self.assertContains(
                    response,
                    "Piscina Lido Azzurro, viale Rebuzzini 20, 20814 Varedo (MB)",
                )
                self.assertContains(
                    response,
                    "Allenamenti martedì e giovedì 20:30–22:30",
                )

    def test_footer_has_no_navigation_links_when_anonymous_or_logged_in(self):
        for authenticated in (False, True):
            with self.subTest(authenticated=authenticated):
                if authenticated:
                    user = User.objects.create_user(
                        username="footer.test",
                        password="test-pass",
                    )
                    self.client.force_login(user)
                else:
                    self.client.logout()

                response = self.client.get(reverse("homepage"))
                html = response.content.decode()
                footer = html[html.index("<footer"):html.index("</footer>") + len("</footer>")]

                self.assertNotIn("<a ", footer)
                for text in (
                    "Accedi",
                    "Diventa socio",
                    "Recupera password",
                    "Area socio",
                    "Profilo",
                ):
                    self.assertNotIn(text, footer)
                self.assertIn(
                    "Piscina Lido Azzurro, viale Rebuzzini 20, 20814 Varedo (MB)",
                    footer,
                )
                self.assertIn("Allenamenti martedì e giovedì 20:30–22:30", footer)

    def test_authenticated_header_links_to_member_pages_and_logout(self):
        user = User.objects.create_user(username="test.prova", password="test-pass")
        self.client.force_login(user)

        response = self.client.get(reverse("homepage"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Area socio")
        self.assertContains(response, "Profilo")
        self.assertContains(response, "Esci")

    def test_homepage_keeps_registration_and_login_actions_out_of_page_body(self):
        response = self.client.get(reverse("homepage"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'class="home-actions"')
        self.assertNotContains(response, "Accedi all’area soci")
        self.assertContains(response, "Diventa socio")

    def test_homepage_activity_period_and_price_appear_once_outside_description(self):
        oggi = timezone.localdate()
        corso = Corso.objects.create(
            nome="Corso prova dati",
            descrizione="Descrizione libera senza date né prezzi.",
        )
        EdizioneCorso.objects.create(
            corso=corso,
            data_inizio=oggi + timedelta(days=10),
            data_fine=oggi + timedelta(days=20),
            posti_massimi=12,
            prezzo="150.00",
            stato="APERTO_ISCRIZIONI",
        )

        response = self.client.get(reverse("homepage"))
        html = response.content.decode()

        self.assertContains(response, "Periodo:")
        self.assertContains(response, "Quando:")
        self.assertContains(response, "Prezzo:")
        self.assertContains(response, "Descrizione libera senza date né prezzi.")
        self.assertEqual(html.count((oggi + timedelta(days=10)).strftime("%d/%m/%Y")), 1)
        self.assertEqual(html.count((oggi + timedelta(days=20)).strftime("%d/%m/%Y")), 1)
        self.assertEqual(html.count("€150,00"), 1)
