from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse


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
                self.assertContains(response, "Recupera password")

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
