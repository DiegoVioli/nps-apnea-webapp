from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
import json
import re
import smtplib
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.conf import settings
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils.http import urlsafe_base64_encode
from django.utils import timezone
from django.utils.encoding import force_bytes
from openpyxl import load_workbook

from .consensi import TIPI_CONSENSO, consensi_mancanti, versioni_consenso_attuali
from .admin import IscrizioneCorsoAdmin, RichiestaInformazioniAdmin, StatoSaldoListFilter
from .forms import SocioLoginForm
from .gare import conferma_iscrizione_gara, invia_email_conferma_gara
from .models import (
    Attivita,
    ConsensoSocio,
    Corso,
    DichiarazioneGara,
    EdizioneCorso,
    Gara,
    IscrizioneAttivita,
    IscrizioneCorso,
    IscrizioneGara,
    IscrizioneAbbonamento,
    ModificaScadenzaCertificato,
    Pagamento,
    PacchettoAbbonamento,
    PromemoriaCertificato,
    RichiestaInformazioni,
    RiepilogoCertificatiAmministratori,
    RisultatoGara,
    Socio,
    StagioneAbbonamento,
    TurnoAllenamento,
)

DOCUMENTI_CONSENSO_TEST = {
    "regolamento": {"versione": "1.0", "url": "/regolamento.pdf"},
    "privacy": {"versione": "2.1", "url": "/privacy.pdf"},
    "foto_video": {"versione": "1.2", "url": "/foto-video.pdf"},
}


@override_settings(
    DOCUMENTI_CONSENSO=DOCUMENTI_CONSENSO_TEST,
    PAGAMENTI_INTESTATARIO="A.S.D. Pagamenti Test",
    PAGAMENTI_IBAN="IT0000000000000000000000000",
    PAGAMENTI_BANCA="Banca di test",
)
class PagamentiTest(TestCase):
    def setUp(self):
        oggi = timezone.localdate()
        self.user = User.objects.create_user(
            username="pagamenti",
            first_name="Ada",
            last_name="Rossi",
        )
        self.socio = Socio.objects.create(
            user=self.user,
            codice_fiscale="PAGAMENTITEST000",
            data_nascita=oggi - timedelta(days=365 * 30),
            stato="ATTIVO",
        )
        self.altro_socio = Socio.objects.create(
            codice_fiscale="PAGAMENTIALTRO00",
            data_nascita=oggi - timedelta(days=365 * 25),
        )
        self.corso = Corso.objects.create(
            nome="Corso pagamenti",
            descrizione="Test dei pagamenti",
        )
        self.edizione = EdizioneCorso.objects.create(
            corso=self.corso,
            data_inizio=oggi + timedelta(days=10),
            data_fine=oggi + timedelta(days=20),
            termine_iscrizioni=oggi + timedelta(days=5),
            termine_disiscrizione=oggi + timedelta(days=5),
            posti_massimi=10,
            prezzo="100.00",
            stato="APERTO_ISCRIZIONI",
        )
        self.iscrizione = IscrizioneCorso.objects.create(
            socio=self.socio,
            edizione=self.edizione,
        )
        self.attivita = Attivita.objects.create(
            nome="Attività test",
            data=oggi + timedelta(days=30),
            luogo="Piscina",
            termine_iscrizioni=oggi + timedelta(days=20),
            termine_disiscrizione=oggi + timedelta(days=20),
            prezzo="50.00",
        )
        self.iscrizione_attivita = IscrizioneAttivita.objects.create(
            socio=self.socio,
            attivita=self.attivita,
        )

    def crea_pagamento(self, importo, tipo_movimento="UNICO", **kwargs):
        return Pagamento.objects.create(
            socio=self.socio,
            causale="CORSO",
            tipo_movimento=tipo_movimento,
            importo=importo,
            iscrizione_corso=self.iscrizione,
            **kwargs,
        )

    def test_stato_saldo_filter_considera_quota_finale_delle_iscrizioni_annullate(self):
        edizione_saldata = EdizioneCorso.objects.create(
            corso=self.corso,
            data_inizio=self.edizione.data_inizio,
            data_fine=self.edizione.data_fine,
            termine_iscrizioni=self.edizione.termine_iscrizioni,
            termine_disiscrizione=self.edizione.termine_disiscrizione,
            posti_massimi=10,
            prezzo="20.00",
            stato="APERTO_ISCRIZIONI",
        )
        iscrizione_saldata = IscrizioneCorso.objects.create(
            socio=self.socio,
            edizione=edizione_saldata,
        )
        Pagamento.objects.create(
            socio=self.socio,
            causale="CORSO",
            importo="25.00",
            iscrizione_corso=iscrizione_saldata,
        )
        Pagamento.objects.create(
            socio=self.socio,
            causale="CORSO",
            tipo_movimento="RIMBORSO",
            importo="5.00",
            iscrizione_corso=iscrizione_saldata,
        )
        edizione_annullata = EdizioneCorso.objects.create(
            corso=self.corso,
            data_inizio=self.edizione.data_inizio,
            data_fine=self.edizione.data_fine,
            termine_iscrizioni=self.edizione.termine_iscrizioni,
            termine_disiscrizione=self.edizione.termine_disiscrizione,
            posti_massimi=10,
            prezzo="10.00",
            stato="APERTO_ISCRIZIONI",
        )
        iscrizione_annullata = IscrizioneCorso.objects.create(
            socio=self.socio,
            edizione=edizione_annullata,
            stato="ANNULLATA",
        )
        iscrizione_annullata.quota_finale_annullamento = Decimal("12.00")
        iscrizione_annullata.save(update_fields=("quota_finale_annullamento",))
        Pagamento.objects.create(
            socio=self.socio,
            causale="CORSO",
            importo="5.00",
            iscrizione_corso=iscrizione_annullata,
        )

        model_admin = IscrizioneCorsoAdmin(IscrizioneCorso, admin.site)
        request = RequestFactory().get("/admin/?saldo=da_saldare")
        filtro = StatoSaldoListFilter(
            request,
            request.GET.copy(),
            IscrizioneCorso,
            model_admin,
        )
        da_saldare = filtro.queryset(request, IscrizioneCorso.objects.all())
        self.assertEqual(
            set(da_saldare),
            {self.iscrizione, iscrizione_annullata},
        )

        request = RequestFactory().get("/admin/?saldo=saldati")
        filtro = StatoSaldoListFilter(
            request,
            request.GET.copy(),
            IscrizioneCorso,
            model_admin,
        )
        saldati = filtro.queryset(request, IscrizioneCorso.objects.all())
        self.assertEqual(list(saldati), [iscrizione_saldata])

    def test_admin_mostra_da_definire_per_quota_e_residuo_annullati(self):
        self.iscrizione.stato = "ANNULLATA"
        self.iscrizione.save(update_fields=("stato",))
        staff = User.objects.create_superuser(
            username="staff_quota_non_definita",
            email="staff-quota-non-definita@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)

        response = self.client.get(
            reverse("admin:anagrafica_iscrizionecorso_changelist"),
            {"stato__exact": "ANNULLATA"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Da definire")
        self.assertNotContains(response, "€ 100,00")
        self.assertContains(response, str(self.iscrizione.pk))

    def test_saldi_da_incassare_richiede_staff_e_mostra_links_admin(self):
        response = self.client.get(reverse("saldi_da_incassare"))
        self.assertEqual(response.status_code, 302)

        oggi = timezone.localdate()
        pacchetto = PacchettoAbbonamento.objects.create(
            nome="Abbonamento saldo",
        )
        abbonamento = StagioneAbbonamento.objects.create(
            pacchetto=pacchetto,
            stagione="2026/2027",
            prezzo="120.00",
            data_inizio=oggi + timedelta(days=20),
            data_fine=oggi + timedelta(days=100),
            termine_disiscrizione=oggi + timedelta(days=10),
        )
        iscrizione_abbonamento = IscrizioneAbbonamento.objects.create(
            socio=self.socio,
            abbonamento=abbonamento,
        )
        gara = Gara.objects.create(
            nome="Gara saldo",
            data_gara=oggi + timedelta(days=30),
            termine_iscrizioni=oggi + timedelta(days=20),
            termine_disiscrizione=oggi + timedelta(days=15),
            prezzo="40.00",
            discipline=["DYN"],
        )
        iscrizione_gara = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=gara,
        )
        self.iscrizione_attivita.stato = "ANNULLATA"
        self.iscrizione_attivita.quota_finale_annullamento = Decimal("25.00")
        self.iscrizione_attivita.save(
            update_fields=("stato", "quota_finale_annullamento")
        )

        staff = User.objects.create_superuser(
            username="staff_saldi",
            email="staff-saldi@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)
        response = self.client.get(reverse("saldi_da_incassare"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ada Rossi")
        self.assertContains(response, "Corso: Corso pagamenti")
        self.assertContains(response, "Attività: Attività test")
        self.assertContains(response, "Abbonamento: Abbonamento saldo (2026/2027)")
        self.assertContains(response, "Gara: Gara saldo")
        self.assertContains(
            response,
            reverse("admin:anagrafica_iscrizionecorso_change", args=(self.iscrizione.pk,)),
        )
        self.assertContains(
            response,
            reverse(
                "admin:anagrafica_iscrizioneabbonamento_change",
                args=(iscrizione_abbonamento.pk,),
            ),
        )
        self.assertContains(
            response,
            reverse("admin:anagrafica_iscrizionegara_change", args=(iscrizione_gara.pk,)),
        )

        admin_index = self.client.get(reverse("admin:index"))
        self.assertContains(admin_index, reverse("saldi_da_incassare"))
        self.assertContains(admin_index, reverse("crediti_soci"))

    def test_export_saldi_da_incassare_restituisce_le_stesse_righe_excel(self):
        staff = User.objects.create_superuser(
            username="staff_export_saldi",
            email="staff-export-saldi@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)

        response = self.client.get(
            reverse("saldi_da_incassare"),
            {"export": "xlsx"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        righe = list(workbook.active.iter_rows(values_only=True))
        self.assertEqual(
            righe[0],
            (
                "Socio",
                "Tipologia e attività",
                "Quota",
                "Versato",
                "Residuo",
                "Rimborsato",
                "Admin",
            ),
        )
        self.assertEqual(len(righe), 3)
        self.assertTrue(any(str(riga[1]).startswith("Corso:") for riga in righe[1:]))
        self.assertTrue(
            any(str(riga[1]).startswith("Attività:") for riga in righe[1:])
        )

    def test_crediti_soci_richiede_staff_e_distingue_annullamenti_da_definire(self):
        response = self.client.get(reverse("crediti_soci"))
        self.assertEqual(response.status_code, 302)

        Pagamento.objects.create(
            socio=self.socio,
            causale="CORSO",
            importo="120.00",
            iscrizione_corso=self.iscrizione,
        )
        Pagamento.objects.create(
            socio=self.socio,
            causale="CORSO",
            tipo_movimento="RIMBORSO",
            importo="15.00",
            iscrizione_corso=self.iscrizione,
        )

        staff = User.objects.create_superuser(
            username="staff_crediti",
            email="staff-crediti@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)
        response = self.client.get(reverse("crediti_soci"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Crediti residui soci")
        self.assertContains(response, "Credito disponibile")
        self.assertContains(response, "€ 5,00")
        self.assertEqual(self.socio.credito_disponibile, Decimal("5.00"))

        self.iscrizione.stato = "ANNULLATA"
        self.iscrizione.save(update_fields=("stato",))
        response = self.client.get(reverse("crediti_soci"))

        self.assertContains(response, "Da definire")
        self.assertContains(response, "Saldi da incassare")
        self.assertNotContains(response, "105.00")
        self.assertNotContains(response, "15.00")
        self.assertContains(
            response,
            reverse(
                "admin:anagrafica_iscrizionecorso_change",
                args=(self.iscrizione.pk,),
            ),
        )

        self.iscrizione.quota_finale_annullamento = Decimal("90.00")
        self.iscrizione.save(update_fields=("quota_finale_annullamento",))
        response = self.client.get(reverse("crediti_soci"))

        self.assertContains(response, "Credito disponibile")
        self.assertContains(response, "€ 90,00")
        self.assertContains(response, "€ 105,00")
        self.assertContains(response, "€ 15,00")
        self.assertEqual(self.socio.credito_disponibile, Decimal("15.00"))

    def test_riepilogo_calcola_versamenti_caparra_residuo_e_rimborsi(self):
        self.crea_pagamento("30.00", tipo_movimento="CAPARRA")
        self.crea_pagamento("40.00", tipo_movimento="ACCONTO")
        self.crea_pagamento("10.00", tipo_movimento="RIMBORSO")

        self.iscrizione.refresh_from_db()
        self.assertEqual(self.iscrizione.totale_versato, Decimal("60.00"))
        self.assertEqual(self.iscrizione.caparra_versata, Decimal("20.00"))
        self.assertEqual(self.iscrizione.residuo_da_pagare, Decimal("40.00"))
        self.assertEqual(
            self.iscrizione.stato_pagamento_label,
            "Versato € 60,00 · Residuo € 40,00",
        )

        self.crea_pagamento("100.00", tipo_movimento="RIMBORSO")
        self.iscrizione.refresh_from_db()
        self.assertEqual(self.iscrizione.caparra_versata, Decimal("0.00"))

    def test_eccedenza_crea_credito_e_rimborso_e_riduce_il_saldo(self):
        self.crea_pagamento("120.00")

        self.iscrizione.refresh_from_db()
        self.assertEqual(self.iscrizione.residuo_da_pagare, Decimal("0.00"))
        self.assertEqual(self.iscrizione.credito_disponibile, Decimal("20.00"))
        self.assertEqual(
            self.iscrizione.stato_pagamento_label,
            "Saldato · Credito € 20,00",
        )
        self.assertEqual(self.socio.credito_disponibile, Decimal("20.00"))

        Pagamento.objects.create(
            socio=self.socio,
            causale="CORSO",
            tipo_movimento="RIMBORSO",
            importo="15.00",
            iscrizione_corso=self.iscrizione,
        )
        self.iscrizione.refresh_from_db()
        self.assertEqual(self.iscrizione.totale_rimborsato, Decimal("15.00"))
        self.assertEqual(self.iscrizione.credito_disponibile, Decimal("5.00"))
        self.assertEqual(self.socio.credito_disponibile, Decimal("5.00"))

    def test_rimborso_riduce_il_totale_e_il_credito_delliscrizione(self):
        self.crea_pagamento("30.00")
        rimborso = Pagamento.objects.create(
            socio=self.socio,
            causale="CORSO",
            tipo_movimento="RIMBORSO",
            importo=Decimal("31.00"),
            iscrizione_corso=self.iscrizione,
        )
        self.iscrizione.refresh_from_db()
        self.assertEqual(self.iscrizione.totale_versato, Decimal("-1.00"))
        self.assertEqual(self.iscrizione.totale_rimborsato, Decimal("31.00"))
        self.assertEqual(rimborso.tipo_movimento, "RIMBORSO")

    def test_quota_finale_annullamento_richiede_iscrizione_annullata_e_non_negativa(self):
        self.iscrizione.quota_finale_annullamento = Decimal("10.00")
        with self.assertRaises(ValidationError):
            self.iscrizione.save()

        self.iscrizione.stato = "ANNULLATA"
        self.iscrizione.quota_finale_annullamento = Decimal("-0.01")
        with self.assertRaises(ValidationError):
            self.iscrizione.save()

    def test_dashboard_mostra_credito_disponibile_e_rimborsi_registrati(self):
        self.iscrizione_attivita.delete()
        self.crea_pagamento("120.00")
        Pagamento.objects.create(
            socio=self.socio,
            causale="CORSO",
            tipo_movimento="RIMBORSO",
            importo="10.00",
            iscrizione_corso=self.iscrizione,
            riferimento="RIMBORSO-TEST",
        )
        ConsensoSocio.objects.bulk_create(
            [
                ConsensoSocio(
                    socio=self.socio,
                    tipo=tipo,
                    versione_modulo=DOCUMENTI_CONSENSO_TEST[chiave]["versione"],
                    accettato_il=timezone.now(),
                    indirizzo_ip="127.0.0.1",
                )
                for tipo, chiave, _ in TIPI_CONSENSO
            ]
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, "Saldato · Credito € 10,00")
        self.assertContains(response, "Credito disponibile")
        self.assertContains(response, "Rimborsi registrati complessivamente")
        self.assertContains(response, "RIMBORSO-TEST")

    def test_sconto_fisso_riduce_la_quota_dovuta_e_il_residuo(self):
        self.iscrizione.sconto_importo = Decimal("15.00")
        self.iscrizione.save(update_fields=("sconto_importo",))

        self.assertEqual(self.iscrizione.quota_listino, Decimal("100.00"))
        self.assertEqual(self.iscrizione.importo_sconto, Decimal("15.00"))
        self.assertEqual(self.iscrizione.quota_dovuta, Decimal("85.00"))
        self.assertEqual(self.iscrizione.residuo_da_pagare, Decimal("85.00"))

        self.iscrizione.sconto_importo = Decimal("150.00")
        self.iscrizione.save(update_fields=("sconto_importo",))
        self.assertEqual(self.iscrizione.importo_sconto, Decimal("100.00"))
        self.assertEqual(self.iscrizione.quota_dovuta, Decimal("0.00"))

    def test_sconto_percentuale_calcola_quota_netta_e_residuo(self):
        self.iscrizione.sconto_percentuale = Decimal("12.50")
        self.iscrizione.save(update_fields=("sconto_percentuale",))
        self.crea_pagamento("10.00")

        self.assertEqual(self.iscrizione.importo_sconto, Decimal("12.50"))
        self.assertEqual(self.iscrizione.quota_dovuta, Decimal("87.50"))
        self.assertEqual(self.iscrizione.residuo_da_pagare, Decimal("77.50"))

    def test_sconto_rifiuta_valori_fuori_range_e_doppia_impostazione(self):
        configurazioni_non_valide = (
            (Decimal("-1.00"), Decimal("0.00")),
            (Decimal("0.00"), Decimal("-0.01")),
            (Decimal("0.00"), Decimal("100.01")),
            (Decimal("1.00"), Decimal("5.00")),
        )
        for importo, percentuale in configurazioni_non_valide:
            with self.subTest(importo=importo, percentuale=percentuale):
                self.iscrizione.sconto_importo = importo
                self.iscrizione.sconto_percentuale = percentuale
                with self.assertRaises(ValidationError):
                    self.iscrizione.save()

    def test_pagamento_puo_auto_popolare_il_socio_dall_iscrizione(self):
        pagamento = Pagamento(
            causale="CORSO",
            importo=Decimal("10.00"),
            iscrizione_corso=self.iscrizione,
        )
        pagamento.save()

        self.assertEqual(pagamento.socio, self.socio)

    def test_clean_rifiuta_importo_non_positivo(self):
        pagamento = Pagamento(
            socio=self.socio,
            causale="CORSO",
            importo=Decimal("0.00"),
            iscrizione_corso=self.iscrizione,
        )

        with self.assertRaises(ValidationError):
            pagamento.clean()

    def test_clean_rifiuta_socio_incoerente(self):
        pagamento = Pagamento(
            socio=self.altro_socio,
            causale="CORSO",
            importo=Decimal("10.00"),
            iscrizione_corso=self.iscrizione,
        )

        with self.assertRaises(ValidationError):
            pagamento.clean()

    def test_clean_rifiuta_causale_non_coerente(self):
        pagamento = Pagamento(
            socio=self.socio,
            causale="ATTIVITA",
            importo=Decimal("10.00"),
            iscrizione_corso=self.iscrizione,
        )

        with self.assertRaises(ValidationError):
            pagamento.clean()

    def test_clean_rifiuta_collegamento_a_due_iscrizioni(self):
        pagamento = Pagamento(
            socio=self.socio,
            causale="CORSO",
            importo=Decimal("10.00"),
            iscrizione_corso=self.iscrizione,
            iscrizione_attivita=self.iscrizione_attivita,
        )

        with self.assertRaises(ValidationError):
            pagamento.clean()

    def test_dashboard_mostra_stato_e_causale_solo_se_restano_importi(self):
        self.iscrizione.sconto_importo = Decimal("10.00")
        self.iscrizione.save(update_fields=("sconto_importo",))
        ConsensoSocio.objects.bulk_create(
            [
                ConsensoSocio(
                    socio=self.socio,
                    tipo=tipo,
                    versione_modulo=DOCUMENTI_CONSENSO_TEST[chiave]["versione"],
                    accettato_il=timezone.now(),
                    indirizzo_ip="127.0.0.1",
                )
                for tipo, chiave, _ in TIPI_CONSENSO
            ]
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, "Da versare € 90,00")
        self.assertContains(response, "Sconto applicato")
        self.assertContains(response, "quota ridotta")
        self.assertContains(
            response,
            f"NPS-CORSO{self.iscrizione.pk}-ROSSI",
        )
        self.assertContains(response, "Coordinate per il pagamento", count=2)
        self.assertContains(response, "A.S.D. Pagamenti Test")
        self.assertContains(response, "IT0000000000000000000000000")
        self.assertContains(response, "Non ci sono ancora movimenti di pagamento registrati.")

        self.crea_pagamento("90.00", riferimento="TRN-TEST")
        Pagamento.objects.create(
            socio=self.socio,
            causale="ATTIVITA",
            importo="50.00",
            iscrizione_attivita=self.iscrizione_attivita,
        )
        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, "Saldato")
        self.assertContains(response, "Storico pagamenti registrati")
        self.assertContains(response, "TRN-TEST")
        self.assertContains(response, "Bonifico")
        self.assertNotContains(response, "Coordinate per il pagamento")
        self.assertNotContains(
            response,
            "Non ci sono ancora movimenti di pagamento registrati.",
        )
        self.assertNotContains(
            response,
            f"NPS-CORSO{self.iscrizione.pk}-ROSSI",
        )


class ModuliItalianiTests(TestCase):
    def test_login_fields_have_italian_labels(self):
        form = SocioLoginForm()

        self.assertEqual(form.fields["username"].label, "Nome utente")
        self.assertEqual(form.fields["password"].label, "Password")

    def test_login_page_contains_password_reset_link(self):
        response = self.client.get(reverse("login"))

        self.assertContains(response, reverse("password_reset"))
        self.assertContains(response, "Password dimenticata?")


class RecuperoPasswordTests(TestCase):
    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        DEFAULT_FROM_EMAIL="web@example.com",
    )
    def test_reset_request_is_neutral_and_sends_registered_user_email(self):
        get_user_model().objects.create_user(
            username="test.prova",
            email="test.prova@example.com",
            password="PasswordProvvisoria123!",
        )

        response = self.client.post(
            reverse("password_reset"),
            {"email": "test.prova@example.com"},
        )

        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "Recupero password NPS Apnea")
        self.assertIn("password-reset", mail.outbox[0].body)
        reset_url = re.search(r"https?://[^\s]+", mail.outbox[0].body).group(0)
        html_body, mimetype = mail.outbox[0].alternatives[0]
        self.assertEqual(mimetype, "text/html")
        self.assertIn("Reimposta password", html_body)
        self.assertIn(f'href="{reset_url}"', html_body)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_reset_request_unknown_email_remains_neutral(self):
        response = self.client.post(
            reverse("password_reset"),
            {"email": "nonregistrato@example.com"},
        )

        self.assertRedirects(response, reverse("password_reset_done"))
        done_response = self.client.get(reverse("password_reset_done"))
        self.assertContains(done_response, "Se l'indirizzo email è registrato")
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        DEFAULT_FROM_EMAIL="web@example.com",
    )
    def test_valid_reset_link_changes_password(self):
        user = get_user_model().objects.create_user(
            username="test.prova",
            email="test.prova@example.com",
            password="VecchiaPassword123!",
        )
        self.client.post(
            reverse("password_reset"),
            {"email": "test.prova@example.com"},
        )

        match = re.search(
            r"/password-reset/([^/\s]+)/([^/\s]+)/",
            mail.outbox[0].body,
        )
        self.assertIsNotNone(match)
        confirm_url = reverse(
            "password_reset_confirm",
            kwargs={"uidb64": match.group(1), "token": match.group(2)},
        )

        confirm_response = self.client.get(confirm_url)
        set_password_url = confirm_response.url
        response = self.client.post(
            set_password_url,
            {
                "new_password1": "NuovaPassword456!",
                "new_password2": "NuovaPassword456!",
            },
        )

        self.assertRedirects(response, reverse("password_reset_complete"))
        user.refresh_from_db()
        self.assertTrue(user.check_password("NuovaPassword456!"))
        self.assertFalse(user.check_password("VecchiaPassword123!"))

    def test_invalid_reset_link_is_rejected(self):
        uid = urlsafe_base64_encode(force_bytes(999999))
        response = self.client.get(
            reverse(
                "password_reset_confirm",
                kwargs={"uidb64": uid, "token": "token-non-valido"},
            )
        )

        self.assertContains(response, "Link non valido")

    @override_settings(PASSWORD_RESET_TIMEOUT=1)
    def test_expired_reset_link_is_rejected(self):
        user = get_user_model().objects.create_user(
            username="test.scaduto",
            email="test.scaduto@example.com",
            password="VecchiaPassword123!",
        )
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        expired_timestamp = 1
        token = default_token_generator._make_token_with_timestamp(
            user,
            expired_timestamp,
            settings.SECRET_KEY,
        )

        response = self.client.get(
            reverse(
                "password_reset_confirm",
                kwargs={"uidb64": uid, "token": token},
            )
        )

        self.assertContains(response, "Link non valido")


class HomepageOfferteTest(TestCase):
    def setUp(self):
        self.pacchetto = PacchettoAbbonamento.objects.create(nome='Abbonamento Base')
        self.inizio = date(2026, 9, 1)
        self.fine = date(2027, 6, 30)

    def crea_offerta(self, stagione, **kwargs):
        return StagioneAbbonamento.objects.create(
            pacchetto=self.pacchetto,
            stagione=stagione,
            prezzo='120.00',
            data_inizio=self.inizio,
            data_fine=self.fine,
            **kwargs,
        )

    def test_homepage_mostra_solo_offerte_attive_selezionate_e_il_prezzo_se_abilitato(self):
        self.crea_offerta('2026/2027')
        self.crea_offerta('2027/2028', attivo=True, mostra_in_homepage=True)
        self.crea_offerta(
            '2028/2029',
            attivo=True,
            mostra_in_homepage=True,
            mostra_prezzo_in_homepage=True,
        )
        self.crea_offerta('2029/2030', attivo=False, mostra_in_homepage=True)

        response = self.client.get(reverse('homepage'))

        self.assertContains(response, '2027/2028')
        self.assertContains(response, '2028/2029')
        self.assertNotContains(response, '2026/2027')
        self.assertNotContains(response, '2029/2030')
        self.assertEqual(response.content.decode().count('Prezzo: €120,00'), 1)


class HomepageAttivitaTests(TestCase):
    def test_homepage_mostra_corsi_aperti_e_solo_offerte_visibili_e_attive(self):
        oggi = timezone.localdate()
        corso = Corso.objects.create(
            nome="Corso pubblico",
            descrizione="Corso aperto alle iscrizioni.",
        )
        edizione = EdizioneCorso.objects.create(
            corso=corso,
            data_inizio=oggi,
            data_fine=oggi + timedelta(days=20),
            posti_massimi=12,
            prezzo="150.00",
            stato="APERTO_ISCRIZIONI",
        )
        pacchetto = PacchettoAbbonamento.objects.create(
            nome="Allenamento esposto",
            descrizione="Allenamento in piscina.",
        )
        offerta = StagioneAbbonamento.objects.create(
            pacchetto=pacchetto,
            stagione="2026/2027",
            prezzo="200.00",
            data_inizio=oggi,
            data_fine=oggi + timedelta(days=60),
            attivo=True,
            mostra_in_homepage=True,
        )
        pacchetto_nascosto = PacchettoAbbonamento.objects.create(
            nome="Allenamento non esposto",
        )
        StagioneAbbonamento.objects.create(
            pacchetto=pacchetto_nascosto,
            stagione="2026/2027",
            prezzo="180.00",
            data_inizio=oggi,
            data_fine=oggi + timedelta(days=60),
            attivo=True,
        )
        pacchetto_inattivo = PacchettoAbbonamento.objects.create(
            nome="Allenamento inattivo",
        )
        StagioneAbbonamento.objects.create(
            pacchetto=pacchetto_inattivo,
            stagione="2026/2027",
            prezzo="100.00",
            data_inizio=oggi,
            data_fine=oggi + timedelta(days=60),
            attivo=False,
            mostra_in_homepage=True,
        )

        response = self.client.get(reverse("homepage"))

        self.assertContains(response, "Corso pubblico")
        self.assertContains(response, "Allenamento esposto")
        self.assertNotContains(response, "Allenamento non esposto")
        self.assertNotContains(response, "Allenamento inattivo")
        self.assertNotContains(response, "€200,00")
        self.assertContains(response, "€150,00")
        self.assertContains(
            response,
            reverse("richiesta_informazioni", args=("corso", edizione.pk)),
        )
        self.assertContains(
            response,
            reverse("richiesta_informazioni", args=("allenamento", offerta.pk)),
        )

    def test_link_staff_visibile_solo_agli_utenti_staff(self):
        staff = User.objects.create_user(username="staff_home", is_staff=True)
        socio = User.objects.create_user(username="socio_home")
        link_staff_names = (
            "pagina_staff_certificati",
            "saldi_da_incassare",
            "crediti_soci",
            "admin:index",
        )

        response_anonymous = self.client.get(reverse("homepage"))
        for link_name in link_staff_names:
            with self.subTest(user="anonymous", link=link_name):
                self.assertNotContains(response_anonymous, reverse(link_name))

        self.client.force_login(staff)
        response_staff = self.client.get(reverse("homepage"))
        for link_name in link_staff_names:
            with self.subTest(user="staff", link=link_name):
                self.assertContains(response_staff, reverse(link_name), count=1)

        self.client.force_login(socio)
        response_socio = self.client.get(reverse("homepage"))
        for link_name in link_staff_names:
            with self.subTest(user="member", link=link_name):
                self.assertNotContains(response_socio, reverse(link_name))


class RichiestaInformazioniTests(TestCase):
    def setUp(self):
        self.oggi = timezone.localdate()
        self.corso = Corso.objects.create(
            nome="Corso richiesta informazioni",
            descrizione="Dettagli del corso.",
        )
        self.edizione = EdizioneCorso.objects.create(
            corso=self.corso,
            data_inizio=self.oggi + timedelta(days=7),
            data_fine=self.oggi + timedelta(days=30),
            posti_massimi=10,
            prezzo="100.00",
            stato="APERTO_ISCRIZIONI",
        )

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        DEFAULT_FROM_EMAIL="web@example.com",
    )
    def test_course_request_is_saved_and_notifies_staff(self):
        staff = User.objects.create_user(
            username="staff_richieste",
            email="staff@example.com",
            is_staff=True,
        )
        response = self.client.post(
            reverse(
                "richiesta_informazioni",
                args=("corso", self.edizione.pk),
            ),
            {
                "nome": "Ada Apnea",
                "email": "ada@example.com",
                "messaggio": "Vorrei sapere come partecipare.",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Lo staff ti risponderà")
        richiesta = RichiestaInformazioni.objects.get()
        self.assertEqual(richiesta.edizione_corso, self.edizione)
        self.assertEqual(richiesta.email, "ada@example.com")
        self.assertIsNotNone(richiesta.email_notificata_il)
        self.assertEqual(mail.outbox[0].to, [staff.email])
        self.assertEqual(mail.outbox[0].reply_to, ["ada@example.com"])

    def test_hidden_training_offer_cannot_receive_information_requests(self):
        pacchetto = PacchettoAbbonamento.objects.create(
            nome="Allenamento non pubblicato",
        )
        offerta = StagioneAbbonamento.objects.create(
            pacchetto=pacchetto,
            stagione="Stagione attuale",
            prezzo="150.00",
            data_inizio=self.oggi,
            data_fine=self.oggi + timedelta(days=60),
            attivo=True,
        )

        response = self.client.get(
            reverse("richiesta_informazioni", args=("allenamento", offerta.pk))
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(RichiestaInformazioni.objects.exists())

    def test_invalid_request_is_not_saved(self):
        response = self.client.post(
            reverse(
                "richiesta_informazioni",
                args=("corso", self.edizione.pk),
            ),
            {
                "nome": "Ada",
                "email": "indirizzo-non-valido",
                "messaggio": "Richiesta.",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(RichiestaInformazioni.objects.exists())


class RichiestaInformazioniAdminTests(TestCase):
    def test_requests_are_read_only_in_admin(self):
        model_admin = RichiestaInformazioniAdmin(
            RichiestaInformazioni,
            admin.site,
        )
        request = RequestFactory().get("/admin/")

        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))


class PaginaCertificatiStaffTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            username="staff_certificati",
            is_staff=True,
        )
        self.socio_user = User.objects.create_user(
            username="socio_certificati",
            first_name="Mario",
            last_name="Rossi",
        )
        self.socio = Socio.objects.create(
            user=self.socio_user,
            codice_fiscale="RSSMRA80A01H501U",
            data_nascita=date(1980, 1, 1),
            stato="ATTIVO",
            scadenza_certificato_medico=timezone.localdate() - timedelta(days=1),
        )

    def test_pagina_riservata_agli_staff_e_mostra_solo_certificati_scaduti_o_prossimi(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("pagina_staff_certificati"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Mario Rossi")

        socio = User.objects.create_user(username="socio_non_staff")
        self.client.force_login(socio)
        self.assertEqual(
            self.client.get(reverse("pagina_staff_certificati")).status_code,
            403,
        )

        self.client.logout()
        response_anonimo = self.client.get(reverse("pagina_staff_certificati"))
        self.assertRedirects(
            response_anonimo,
            f"{reverse('login')}?next={reverse('pagina_staff_certificati')}",
        )

    def test_staff_puo_aggiornare_la_scadenza_e_l_intervento_viene_registrato(self):
        self.client.force_login(self.staff)
        nuova_scadenza = timezone.localdate() + timedelta(days=365)

        response = self.client.post(
            reverse("modifica_scadenza_certificato", args=(self.socio.pk,)),
            {"nuova_scadenza": nuova_scadenza.isoformat()},
        )

        self.assertRedirects(response, reverse("pagina_staff_certificati"))
        self.socio.refresh_from_db()
        self.assertEqual(self.socio.scadenza_certificato_medico, nuova_scadenza)
        modifica = ModificaScadenzaCertificato.objects.get(socio=self.socio)
        self.assertEqual(modifica.scadenza_precedente, timezone.localdate() - timedelta(days=1))
        self.assertEqual(modifica.nuova_scadenza, nuova_scadenza)
        self.assertEqual(modifica.modificato_da, self.staff)

    def test_aggiornamento_certificato_richiede_staff_e_post_valido(self):
        url = reverse("modifica_scadenza_certificato", args=(self.socio.pk,))
        self.client.force_login(self.staff)
        response = self.client.post(url, {"nuova_scadenza": "non-una-data"})

        self.assertEqual(response.status_code, 400)
        self.socio.refresh_from_db()
        self.assertEqual(
            self.socio.scadenza_certificato_medico,
            timezone.localdate() - timedelta(days=1),
        )
        self.assertFalse(ModificaScadenzaCertificato.objects.exists())

        self.client.force_login(User.objects.create_user(username="non_staff_update"))
        self.assertEqual(self.client.post(url, {"nuova_scadenza": "2030-01-01"}).status_code, 403)


@override_settings(CERTIFICATI_API_TOKEN="token-di-test")
class ApiPromemoriaTests(TestCase):
    def crea_socio(self, username, scadenza, stato="ATTIVO"):
        user = User.objects.create_user(
            username=username,
            email=f"{username}@example.com",
            first_name="Nome",
            last_name=username.title(),
        )
        return Socio.objects.create(
            user=user,
            codice_fiscale=f"API{Socio.objects.count():013d}",
            data_nascita=timezone.localdate() - timedelta(days=365 * 30),
            scadenza_certificato_medico=scadenza,
            stato=stato,
        )

    def api_get(self):
        return self.client.get(
            reverse("api_candidati_promemoria"),
            HTTP_AUTHORIZATION="Bearer token-di-test",
        )

    def test_api_requires_a_valid_bearer_token_and_configuration(self):
        response = self.client.get(reverse("api_candidati_promemoria"))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response["WWW-Authenticate"], "Bearer")

        with override_settings(CERTIFICATI_API_TOKEN=""):
            response = self.api_get()
        self.assertEqual(response.status_code, 503)

    def test_candidates_include_only_active_members_due_within_30_days(self):
        oggi = timezone.localdate()
        scaduto = self.crea_socio("scaduto_api", oggi - timedelta(days=2))
        in_scadenza = self.crea_socio("scadenza_api", oggi + timedelta(days=10))
        self.crea_socio("fuori_finestra_api", oggi + timedelta(days=31))
        self.crea_socio(
            "sospeso_api",
            oggi + timedelta(days=5),
            stato="SOSPESO",
        )
        response = self.api_get()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {item["socio_id"] for item in response.json()["soci"]},
            {scaduto.pk, in_scadenza.pk},
        )

        PromemoriaCertificato.objects.create(
            socio=in_scadenza,
            scadenza_certificato=in_scadenza.scadenza_certificato_medico,
            ultima_email_inviata=timezone.now(),
        )
        response = self.api_get()
        self.assertEqual(
            {item["socio_id"] for item in response.json()["soci"]},
            {scaduto.pk},
        )

    def test_api_registers_sent_reminders_idempotently_and_rejects_stale_dates(self):
        socio = self.crea_socio(
            "registrazione_api",
            timezone.localdate() + timedelta(days=10),
        )
        payload = {
            "inviati": [
                {
                    "socio_id": socio.pk,
                    "data_scadenza": socio.scadenza_certificato_medico.isoformat(),
                }
            ]
        }
        url = reverse("api_registra_promemoria_inviati")

        response = self.client.post(
            url,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token-di-test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["registrati"], 1)

        response = self.client.post(
            url,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token-di-test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["gia_registrati"], 1)

        payload["inviati"][0]["data_scadenza"] = (
            timezone.localdate() + timedelta(days=11)
        ).isoformat()
        response = self.client.post(
            url,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token-di-test",
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(PromemoriaCertificato.objects.count(), 1)

    def test_api_rejects_invalid_json_and_duplicate_members_in_same_batch(self):
        url = reverse("api_registra_promemoria_inviati")

        response = self.client.post(
            url,
            data="not-json",
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token-di-test",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("JSON valido", response.json()["errore"])

        socio = self.crea_socio(
            "duplicato_api",
            timezone.localdate() + timedelta(days=12),
        )
        payload = {
            "inviati": [
                {"socio_id": socio.pk, "data_scadenza": socio.scadenza_certificato_medico.isoformat()},
                {"socio_id": socio.pk, "data_scadenza": socio.scadenza_certificato_medico.isoformat()},
            ]
        }

        response = self.client.post(
            url,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token-di-test",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Elenco non valido", response.json()["errore"])

    def test_api_rejects_inactive_members_and_changed_certificate_dates(self):
        oggi = timezone.localdate()
        socio = self.crea_socio("sospeso_api", oggi + timedelta(days=9), stato="SOSPESO")
        payload = {
            "inviati": [
                {
                    "socio_id": socio.pk,
                    "data_scadenza": socio.scadenza_certificato_medico.isoformat(),
                }
            ]
        }

        response = self.client.post(
            reverse("api_registra_promemoria_inviati"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token-di-test",
        )
        self.assertEqual(response.status_code, 409)

        socio_attivo = self.crea_socio("cambiata_api", oggi + timedelta(days=7))
        payload = {
            "inviati": [
                {
                    "socio_id": socio_attivo.pk,
                    "data_scadenza": (oggi + timedelta(days=6)).isoformat(),
                }
            ]
        }

        response = self.client.post(
            reverse("api_registra_promemoria_inviati"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token-di-test",
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(PromemoriaCertificato.objects.count(), 0)


class FlussoSocioTest(TestCase):
    def test_registrazione_crea_socio_attivo_e_redirige_al_dashboard(self):
        response = self.client.post(
            reverse('registrazione'),
            {
                'username': 'alice',
                'first_name': 'Alice',
                'last_name': 'Rossi',
                'email': 'alice@example.com',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
                'codice_fiscale': 'RSSALC80A01H501U',
                'data_nascita': '1980-01-01',
                'consenso_regolamento': 'on',
                'consenso_privacy': 'on',
                'consenso_foto_video': 'on',
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('dashboard'))

        socio = Socio.objects.get(user__username='alice')
        self.assertEqual(socio.stato, 'ATTIVO')
        self.assertIsNotNone(socio.scadenza_quota_sociale)
        self.assertIsNotNone(socio.scadenza_certificato_medico)

    def test_sottoscrizione_abbonamento_per_socio_attivo(self):
        user = get_user_model().objects.create_user(
            username='bob',
            email='bob@example.com',
            password='StrongPass123!',
            first_name='Bob',
            last_name='Verdi',
        )
        socio = Socio.objects.create(
            user=user,
            codice_fiscale='VRDBOB80A01H501U',
            data_nascita=date(1980, 1, 1),
            stato='ATTIVO',
            scadenza_quota_sociale=date.today() + timedelta(days=365),
            scadenza_certificato_medico=date.today() + timedelta(days=365),
        )
        versioni = versioni_consenso_attuali()
        for tipo, _, _ in TIPI_CONSENSO:
            ConsensoSocio.objects.create(
                socio=socio,
                tipo=tipo,
                versione_modulo=versioni[tipo],
                accettato_il=timezone.now(),
            )

        turno = TurnoAllenamento.objects.create(
            nome_turno='Lunedì sera',
            giorno=1,
            orario_inizio='18:00:00',
            orario_fine='19:30:00',
            luogo='Piscina',
            posti_massimi=12,
        )
        pacchetto = PacchettoAbbonamento.objects.create(nome='Base')
        pacchetto.turni.add(turno)

        stagione = StagioneAbbonamento.objects.create(
            pacchetto=pacchetto,
            stagione='Stagione 2026/2027',
            prezzo='120.00',
            data_inizio=date.today(),
            data_fine=date.today() + timedelta(days=180),
            attivo=True,
        )

        self.client.force_login(user)
        response = self.client.get(reverse('sottoscrivi_abbonamento', args=[stagione.pk]))

        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('dashboard'))

        user.socio.refresh_from_db()
        self.assertEqual(user.socio.abbonamento_sottoscritto, stagione)

class PromemoriaCertificatoTests(TestCase):
    def setUp(self):
        self.amministratore = User.objects.create_user(
            username="admin",
            email="admin@example.com",
            is_staff=True,
        )

    def crea_socio(self, username, scadenza, email=None):
        user = User.objects.create_user(
            username=username,
            email=email or f"{username}@example.com",
            first_name="Socio",
        )
        return Socio.objects.create(
            user=user,
            codice_fiscale=f"CF{username.upper().replace('_', '')[:14]:<14}",
            data_nascita=timezone.localdate() - timedelta(days=365 * 30),
            scadenza_certificato_medico=scadenza,
            stato="ATTIVO",
        )

    def crea_corso(self, socio, stato="IN_SVOLGIMENTO", data_fine=None):
        oggi = timezone.localdate()
        corso = Corso.objects.create(nome="Apnea", descrizione="Corso di apnea")
        edizione = EdizioneCorso.objects.create(
            corso=corso,
            data_inizio=oggi,
            data_fine=data_fine or oggi + timedelta(days=10),
            posti_massimi=10,
            prezzo="100.00",
            stato=stato,
        )
        edizione.iscritti.add(socio)
        return edizione

    def test_sends_to_course_and_training_members_within_30_days(self):
        oggi = timezone.localdate()
        scadenza = oggi + timedelta(days=15)
        socio_corso = self.crea_socio("corso", scadenza)
        self.crea_corso(socio_corso)

        socio_allenamento = self.crea_socio("allenamento", scadenza)
        pacchetto = PacchettoAbbonamento.objects.create(nome="Allenamento")
        abbonamento = StagioneAbbonamento.objects.create(
            pacchetto=pacchetto,
            stagione="2026/2027",
            prezzo="200.00",
            data_inizio=oggi - timedelta(days=30),
            data_fine=oggi + timedelta(days=90),
        )
        socio_allenamento.abbonamento_sottoscritto = abbonamento
        socio_allenamento.save(update_fields=("abbonamento_sottoscritto",))

        call_command("invia_promemoria_certificati")

        self.assertEqual(len(mail.outbox), 3)
        email_socio = next(
            email for email in mail.outbox if email.to == [socio_corso.user.email]
        )
        email_riepilogo = next(
            email
            for email in mail.outbox
            if email.subject == "Riepilogo settimanale certificati medici"
        )
        self.assertEqual(email_socio.cc, ["admin@example.com"])
        self.assertIn(scadenza.strftime("%d/%m/%Y"), email_socio.body)
        self.assertIn("non potrai entrare in acqua", email_socio.body)
        self.assertCountEqual(
            email_riepilogo.to, ["admin@example.com"]
        )
        self.assertIn(str(socio_corso), email_riepilogo.body)
        self.assertIn(str(socio_allenamento), email_riepilogo.body)
        self.assertEqual(
            PromemoriaCertificato.objects.filter(
                ultima_email_inviata__isnull=False
            ).count(),
            2,
        )

    def test_sends_weekly_until_certificate_expiry(self):
        socio = self.crea_socio(
            "settimanale", timezone.localdate() + timedelta(days=10)
        )
        self.crea_corso(socio)

        call_command("invia_promemoria_certificati")
        call_command("invia_promemoria_certificati")
        self.assertEqual(len(mail.outbox), 2)

        promemoria = PromemoriaCertificato.objects.get(socio=socio)
        promemoria.ultima_email_inviata = timezone.now() - timedelta(days=7)
        promemoria.save(update_fields=("ultima_email_inviata",))
        call_command("invia_promemoria_certificati")
        self.assertEqual(len(mail.outbox), 3)

    def test_excludes_non_enrolled_expired_and_out_of_window_members(self):
        oggi = timezone.localdate()
        self.crea_socio("non_iscritto", oggi + timedelta(days=10))

        socio_corso_concluso = self.crea_socio(
            "concluso", oggi + timedelta(days=10)
        )
        self.crea_corso(
            socio_corso_concluso,
            stato="CONCLUSO",
            data_fine=oggi + timedelta(days=5),
        )

        socio_fuori_finestra = self.crea_socio(
            "fuori_finestra", oggi + timedelta(days=31)
        )
        self.crea_corso(socio_fuori_finestra)

        socio_scaduto = self.crea_socio("scaduto", oggi - timedelta(days=1))
        self.crea_corso(socio_scaduto)

        call_command("invia_promemoria_certificati")

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Certificati scaduti:", mail.outbox[0].body)
        self.assertIn("scaduto il", mail.outbox[0].body)

    def test_weekly_summary_lists_expired_certificates(self):
        oggi = timezone.localdate()
        socio = self.crea_socio("scaduto", oggi - timedelta(days=1))
        self.crea_corso(socio)

        call_command("invia_promemoria_certificati")

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["admin@example.com"])
        self.assertIn("Certificati scaduti:", mail.outbox[0].body)
        self.assertIn(str(socio), mail.outbox[0].body)

    def test_weekly_summary_says_when_no_certificates_are_due_or_expired(self):
        call_command("invia_promemoria_certificati")

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["admin@example.com"])
        self.assertIn(
            "Non ci sono certificati in scadenza o scaduti.",
            mail.outbox[0].body,
        )

    def test_weekly_summary_is_sent_only_once_every_seven_days(self):
        call_command("invia_promemoria_certificati")
        call_command("invia_promemoria_certificati")
        self.assertEqual(len(mail.outbox), 1)

        riepilogo = RiepilogoCertificatiAmministratori.objects.get(pk=1)
        riepilogo.ultima_email_inviata = timezone.now() - timedelta(days=7)
        riepilogo.save(update_fields=("ultima_email_inviata",))
        call_command("invia_promemoria_certificati")
        self.assertEqual(len(mail.outbox), 2)

    @patch(
        "anagrafica.management.commands.invia_promemoria_certificati.EmailMessage.send",
        side_effect=[
            smtplib.SMTPException("SMTP non disponibile"),
            1,
        ],
    )
    def test_failed_email_is_reported_without_marking_reminder_as_sent(
        self, send_mail_mock
    ):
        socio = self.crea_socio(
            "errore", timezone.localdate() + timedelta(days=10)
        )
        self.crea_corso(socio)

        with self.assertRaises(CommandError):
            call_command("invia_promemoria_certificati")

        promemoria = PromemoriaCertificato.objects.get(socio=socio)
        self.assertIsNone(promemoria.ultima_email_inviata)
        self.assertEqual(send_mail_mock.call_count, 2)

    def test_administrators_are_not_duplicated_in_member_cc(self):
        socio = self.crea_socio("admin_socio", timezone.localdate() + timedelta(days=5))
        self.amministratore.email = socio.user.email
        self.amministratore.save(update_fields=("email",))
        self.crea_corso(socio)

        call_command("invia_promemoria_certificati")

        email_socio = next(
            email for email in mail.outbox if email.to == [socio.user.email]
        )
        self.assertEqual(email_socio.cc, [])


@override_settings(DOCUMENTI_CONSENSO=DOCUMENTI_CONSENSO_TEST)
class DashboardTests(TestCase):
    def registra_consensi(self, socio):
        ConsensoSocio.objects.bulk_create(
            [
                ConsensoSocio(
                    socio=socio,
                    tipo=tipo,
                    versione_modulo=DOCUMENTI_CONSENSO_TEST[chiave]["versione"],
                    accettato_il=timezone.now(),
                    indirizzo_ip="127.0.0.1",
                )
                for tipo, chiave in (
                    ("REGOLAMENTO", "regolamento"),
                    ("PRIVACY", "privacy"),
                    ("FOTO_VIDEO", "foto_video"),
                )
            ]
        )

    def test_staff_links_are_visible_in_dashboard_only_for_staff(self):
        for username, is_staff, codice_fiscale in (
            ("staff_dashboard", True, "STAFFDASHBOARD000"),
            ("socio_dashboard", False, "SOCIODASHBOARD000"),
        ):
            user = User.objects.create_user(
                username=username,
                is_staff=is_staff,
            )
            socio = Socio.objects.create(
                user=user,
                codice_fiscale=codice_fiscale,
                data_nascita=timezone.localdate() - timedelta(days=365 * 30),
                stato="ATTIVO",
            )
            self.registra_consensi(socio)

            self.client.force_login(user)
            response = self.client.get(reverse("dashboard"))

            self.assertEqual(response.status_code, 200)
            if is_staff:
                self.assertContains(
                    response,
                    reverse("pagina_staff_certificati"),
                    count=1,
                )
                self.assertContains(
                    response,
                    reverse("saldi_da_incassare"),
                    count=1,
                )
                self.assertContains(
                    response,
                    reverse("crediti_soci"),
                    count=1,
                )
                self.assertContains(response, reverse("admin:index"), count=1)
            else:
                self.assertNotContains(
                    response,
                    reverse("pagina_staff_certificati"),
                )
                self.assertNotContains(response, reverse("saldi_da_incassare"))
                self.assertNotContains(response, reverse("crediti_soci"))
                self.assertNotContains(response, reverse("admin:index"))

    def test_dashboard_shows_member_status_and_activity_sections(self):
        user = User.objects.create_user(username="membro", first_name="Ada")
        today = timezone.localdate()
        Socio.objects.create(
            user=user,
            codice_fiscale="DASHBOARDTEST000",
            data_nascita=today - timedelta(days=365 * 30),
            scadenza_quota_sociale=today + timedelta(days=30),
            scadenza_certificato_medico=today + timedelta(days=30),
            stato="ATTIVO",
        )
        self.registra_consensi(Socio.objects.get(user=user))
        self.client.force_login(user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ciao, Ada!")
        self.assertContains(response, "Socio in regola")
        self.assertContains(response, "Certificato medico")
        self.assertContains(response, "Allenamenti")
        self.assertContains(response, "Corsi disponibili")

    def test_dashboard_does_not_show_open_courses_past_their_end_date(self):
        user = User.objects.create_user(username="iscritto")
        oggi = timezone.localdate()
        socio = Socio.objects.create(
            user=user,
            codice_fiscale="DASHBOARDEXPIRED",
            data_nascita=oggi - timedelta(days=365 * 30),
            stato="ATTIVO",
        )
        self.registra_consensi(socio)
        corso = Corso.objects.create(nome="Apnea scaduta", descrizione="Corso terminato")
        EdizioneCorso.objects.create(
            corso=corso,
            data_inizio=oggi - timedelta(days=10),
            data_fine=oggi - timedelta(days=1),
            posti_massimi=10,
            prezzo="100.00",
            stato="APERTO_ISCRIZIONI",
        )
        self.client.force_login(user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Apnea scaduta")

    def test_dashboard_requires_current_versions_of_all_consents(self):
        user = User.objects.create_user(username="consensi_obsoleti")
        socio = Socio.objects.create(
            user=user,
            codice_fiscale="DASHBOARDOUTDATED",
            data_nascita=timezone.localdate() - timedelta(days=365 * 30),
            stato="ATTIVO",
        )
        self.registra_consensi(socio)
        ConsensoSocio.objects.filter(
            socio=socio, tipo="PRIVACY"
        ).update(versione_modulo="1.0")
        self.client.force_login(user)

        response = self.client.get(reverse("dashboard"))

        self.assertRedirects(response, reverse("consensi"))

    def test_dashboard_history_includes_only_concluded_enrollments(self):
        user = User.objects.create_user(username="storico")
        oggi = timezone.localdate()
        socio = Socio.objects.create(
            user=user,
            codice_fiscale="DASHBOARDHISTORY",
            data_nascita=oggi - timedelta(days=365 * 30),
            stato="ATTIVO",
        )
        self.registra_consensi(socio)
        corso_concluso = Corso.objects.create(
            nome="Corso concluso",
            descrizione="Edizione conclusa",
        )
        edizione_conclusa = EdizioneCorso.objects.create(
            corso=corso_concluso,
            data_inizio=oggi - timedelta(days=30),
            data_fine=oggi - timedelta(days=1),
            posti_massimi=10,
            prezzo="100.00",
            stato="APERTO_ISCRIZIONI",
        )
        edizione_conclusa.iscritti.add(socio)

        corso_futuro = Corso.objects.create(
            nome="Corso futuro",
            descrizione="Edizione ancora in corso",
        )
        edizione_futura = EdizioneCorso.objects.create(
            corso=corso_futuro,
            data_inizio=oggi,
            data_fine=oggi + timedelta(days=30),
            posti_massimi=10,
            prezzo="100.00",
            stato="IN_SVOLGIMENTO",
        )
        edizione_futura.iscritti.add(socio)
        self.client.force_login(user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Storico iscrizioni")
        self.assertContains(response, "Corso concluso")
        self.assertNotContains(response, "Corso futuro")
        self.assertNotContains(
            response, "Non hai ancora iscrizioni concluse da visualizzare."
        )

    def test_expired_subscribed_offer_appears_in_dashboard_history(self):
        user = User.objects.create_user(username="abbonato")
        oggi = timezone.localdate()
        socio = Socio.objects.create(
            user=user,
            codice_fiscale="DASHBOARDSUBSCRIB",
            data_nascita=oggi - timedelta(days=365 * 30),
            stato="ATTIVO",
        )
        self.registra_consensi(socio)
        pacchetto = PacchettoAbbonamento.objects.create(nome="Storico allenamento")
        offerta = StagioneAbbonamento.objects.create(
            pacchetto=pacchetto,
            stagione="Stagione passata",
            prezzo="200.00",
            data_inizio=oggi - timedelta(days=60),
            data_fine=oggi - timedelta(days=1),
            attivo=False,
        )
        IscrizioneAbbonamento.objects.create(
            socio=socio,
            abbonamento=offerta,
        )
        self.client.force_login(user)

        response_iscrizione = self.client.get(
            reverse("sottoscrivi_abbonamento", args=(offerta.pk,))
        )

        self.assertEqual(response_iscrizione.status_code, 302)
        self.assertEqual(
            IscrizioneAbbonamento.objects.filter(socio=socio).count(),
            1,
        )
        socio.refresh_from_db()
        self.assertIsNone(socio.abbonamento_sottoscritto)
        response_dashboard = self.client.get(reverse("dashboard"))

        self.assertContains(response_dashboard, "Storico allenamento")
        self.assertContains(response_dashboard, "Stagione passata")


class EdizioneCorsoTests(TestCase):
    def crea_edizione(self, stato, data_fine):
        corso = Corso.objects.create(nome="Apnea", descrizione="Corso di apnea")
        return EdizioneCorso.objects.create(
            corso=corso,
            data_inizio=timezone.localdate() - timedelta(days=10),
            data_fine=data_fine,
            posti_massimi=10,
            prezzo="100.00",
            stato=stato,
        )

    def test_expired_course_is_concluded_when_saved(self):
        edizione = self.crea_edizione(
            "APERTO_ISCRIZIONI", timezone.localdate() - timedelta(days=1)
        )

        self.assertEqual(edizione.stato, "CONCLUSO")

    def test_expired_course_cannot_be_reopened_when_saved(self):
        edizione = self.crea_edizione(
            "CONCLUSO", timezone.localdate() - timedelta(days=1)
        )
        edizione.stato = "APERTO_ISCRIZIONI"
        edizione.save(update_fields=("stato",))

        edizione.refresh_from_db()
        self.assertEqual(edizione.stato, "CONCLUSO")

    def test_expired_cancelled_course_remains_cancelled(self):
        edizione = self.crea_edizione(
            "ANNULLATO", timezone.localdate() - timedelta(days=1)
        )

        self.assertEqual(edizione.stato, "ANNULLATO")

    def test_management_command_closes_expired_courses_and_preserves_cancellations(self):
        oggi = timezone.localdate()
        scaduto = self.crea_edizione("CONFERMATO", oggi - timedelta(days=1))
        annullato = self.crea_edizione("ANNULLATO", oggi - timedelta(days=1))
        ancora_aperto = self.crea_edizione("APERTO_ISCRIZIONI", oggi)
        EdizioneCorso.objects.filter(pk=scaduto.pk).update(stato="CONFERMATO")

        call_command("chiudi_corsi_scaduti")

        scaduto.refresh_from_db()
        annullato.refresh_from_db()
        ancora_aperto.refresh_from_db()
        self.assertEqual(scaduto.stato, "CONCLUSO")
        self.assertEqual(annullato.stato, "ANNULLATO")
        self.assertEqual(ancora_aperto.stato, "APERTO_ISCRIZIONI")


class DatiCertificatoMedicoTests(TestCase):
    def test_socio_stores_expiry_date_without_a_certificate_file_field(self):
        socio_fields = {field.name: field for field in Socio._meta.get_fields()}

        self.assertIn("scadenza_certificato_medico", socio_fields)
        self.assertNotIn("file_certificato_medico", socio_fields)


class PublicPageStyleTests(TestCase):
    def test_public_pages_render_with_shared_styles_and_navigation(self):
        pages = (
            ("homepage", "Il mondo del silenzio ti aspetta."),
            ("login", "Accedi all’area soci"),
            ("registrazione", "Crea il tuo account"),
        )

        for url_name, heading in pages:
            with self.subTest(page=url_name):
                response = self.client.get(reverse(url_name))

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, heading)
                self.assertContains(response, "--teal: #087f82")
                self.assertContains(response, 'name="viewport"')


@override_settings(DOCUMENTI_CONSENSO=DOCUMENTI_CONSENSO_TEST)
class ConsensoSocioTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="socio_consensi")
        oggi = timezone.localdate()
        self.socio = Socio.objects.create(
            user=self.user,
            codice_fiscale="CONSENSOTEST000",
            data_nascita=oggi - timedelta(days=365 * 30),
            stato="ATTIVO",
        )

    def dati_consensi(self):
        return {
            "consenso_regolamento": "on",
            "consenso_privacy": "on",
            "consenso_foto_video": "on",
        }

    def test_existing_member_must_accept_all_consents_before_dashboard(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("dashboard"))

        self.assertRedirects(response, reverse("consensi"))
        self.assertContains(
            self.client.get(reverse("consensi")),
            "Accetta e continua",
        )

    def test_accepting_consents_records_timestamp_version_and_remote_ip(self):
        self.client.force_login(self.user)
        prima_dell_accettazione = timezone.now()

        response = self.client.post(reverse("consensi"), self.dati_consensi())

        self.assertRedirects(response, reverse("dashboard"))
        consensi = ConsensoSocio.objects.filter(socio=self.socio)
        self.assertEqual(consensi.count(), 3)
        for consenso in consensi:
            self.assertEqual(
                consenso.versione_modulo,
                DOCUMENTI_CONSENSO_TEST[
                    {
                        "REGOLAMENTO": "regolamento",
                        "PRIVACY": "privacy",
                        "FOTO_VIDEO": "foto_video",
                    }[consenso.tipo]
                ]["versione"],
            )
            self.assertGreaterEqual(
                consenso.accettato_il, prima_dell_accettazione
            )
            self.assertEqual(consenso.indirizzo_ip, "127.0.0.1")

    def test_missing_consent_cannot_be_submitted_or_registered(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("consensi"),
            {"consenso_regolamento": "on", "consenso_privacy": "on"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(ConsensoSocio.objects.filter(socio=self.socio).count(), 0)

    def test_outdated_consents_are_treated_as_missing_until_renewed(self):
        ConsensoSocio.objects.create(
            socio=self.socio,
            tipo="REGOLAMENTO",
            versione_modulo="0.9",
            accettato_il=timezone.now() - timedelta(days=10),
            indirizzo_ip="127.0.0.1",
        )
        ConsensoSocio.objects.create(
            socio=self.socio,
            tipo="PRIVACY",
            versione_modulo="0.9",
            accettato_il=timezone.now() - timedelta(days=10),
            indirizzo_ip="127.0.0.1",
        )

        self.assertEqual(
            consensi_mancanti(self.socio),
            ["REGOLAMENTO", "PRIVACY", "FOTO_VIDEO"],
        )

        self.client.force_login(self.user)
        response = self.client.post(reverse("consensi"), self.dati_consensi())

        self.assertRedirects(response, reverse("dashboard"))
        self.assertEqual(
            ConsensoSocio.objects.filter(socio=self.socio).count(),
            5,
        )

    def test_registration_requires_each_consent(self):
        response = self.client.post(
            reverse("registrazione"),
            {
                "username": "nuovo_senza_consenso",
                "password1": "StrongPass!4831",
                "password2": "StrongPass!4831",
                "codice_fiscale": "NUOVOSOCIO000003",
                "data_nascita": "1990-01-01",
                "consenso_regolamento": "on",
                "consenso_privacy": "on",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="nuovo_senza_consenso").exists())

    def test_registration_records_all_mandatory_consents(self):
        response = self.client.post(
            reverse("registrazione"),
            {
                "username": "nuovo_socio",
                "password1": "StrongPass!4831",
                "password2": "StrongPass!4831",
                "first_name": "Nuovo",
                "last_name": "Socio",
                "email": "nuovo@example.com",
                "codice_fiscale": "NUOVOSOCIO000001",
                "data_nascita": "1990-01-01",
                **self.dati_consensi(),
            },
        )

        self.assertEqual(response.status_code, 302)
        socio = Socio.objects.get(user__username="nuovo_socio")
        self.assertEqual(ConsensoSocio.objects.filter(socio=socio).count(), 3)

    @override_settings(
        DOCUMENTI_CONSENSO={
            "regolamento": {"versione": "DA_CONFIGURARE", "url": ""},
            "privacy": {"versione": "DA_CONFIGURARE", "url": ""},
            "foto_video": {"versione": "DA_CONFIGURARE", "url": ""},
        }
    )
    def test_placeholder_documents_allow_registration_with_provisional_consents(self):
        response = self.client.post(
            reverse("registrazione"),
            {
                "username": "registrazione_bloccata",
                "password1": "StrongPass!4831",
                "password2": "StrongPass!4831",
                "first_name": "Nuovo",
                "last_name": "Socio",
                "email": "nuovo@example.com",
                "codice_fiscale": "NUOVOSOCIO000002",
                "data_nascita": "1990-01-01",
                **self.dati_consensi(),
            },
        )

        self.assertEqual(response.status_code, 302)
        socio = Socio.objects.get(user__username="registrazione_bloccata")
        consensi = ConsensoSocio.objects.filter(socio=socio)
        self.assertEqual(consensi.count(), 3)
        self.assertEqual(
            set(consensi.values_list("versione_modulo", flat=True)),
            {"DA_CONFIGURARE"},
        )


@override_settings(
    DOCUMENTI_CONSENSO=DOCUMENTI_CONSENSO_TEST,
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="gare@example.com",
)
class GareTests(TestCase):
    def setUp(self):
        self.oggi = timezone.localdate()
        self.user = User.objects.create_user(
            username="atleta_gare",
            email="atleta@example.com",
            first_name="Ada",
            last_name="Apnea",
        )
        self.socio = Socio.objects.create(
            user=self.user,
            codice_fiscale="ATLETAGARE000001",
            data_nascita=date(1990, 1, 1),
            stato="ATTIVO",
            scadenza_certificato_medico=self.oggi + timedelta(days=365),
        )
        ConsensoSocio.objects.bulk_create(
            [
                ConsensoSocio(
                    socio=self.socio,
                    tipo=tipo,
                    versione_modulo=DOCUMENTI_CONSENSO_TEST[chiave]["versione"],
                    accettato_il=timezone.now(),
                    indirizzo_ip="127.0.0.1",
                )
                for tipo, chiave, _ in TIPI_CONSENSO
            ]
        )
        self.gara = self.crea_gara()

    def crea_gara(self, **kwargs):
        defaults = {
            "nome": "Trofeo NPS",
            "luogo": "Piscina comunale",
            "data_gara": self.oggi + timedelta(days=30),
            "termine_iscrizioni": self.oggi + timedelta(days=20),
            "termine_disiscrizione": self.oggi + timedelta(days=10),
            "prezzo": "25.00",
            "discipline": ["DYN", "STA", "CNF", "FIM", "DNF", "CWT"],
        }
        defaults.update(kwargs)
        return Gara.objects.create(**defaults)

    def test_dashboard_lists_published_races_and_shows_enrollment_state(self):
        self.crea_gara(
            nome="Gara bozza",
            pubblicata=False,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Trofeo NPS")
        self.assertNotContains(response, "Gara bozza")
        self.assertContains(response, "€ 25,00")
        self.assertContains(
            response,
            reverse("richiedi_iscrizione_gara", args=(self.gara.pk,)),
        )

        IscrizioneGara.objects.create(socio=self.socio, gara=self.gara)
        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, "In attesa di conferma")
        self.assertNotContains(
            response,
            reverse("richiedi_iscrizione_gara", args=(self.gara.pk,)),
        )

    def test_available_races_appear_before_races_with_enrollment_requests(self):
        gara_iscritta = self.crea_gara(
            nome="Gara già richiesta",
            data_gara=self.oggi + timedelta(days=5),
            termine_iscrizioni=self.oggi + timedelta(days=3),
            termine_disiscrizione=self.oggi + timedelta(days=2),
        )
        IscrizioneGara.objects.create(
            socio=self.socio,
            gara=gara_iscritta,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("dashboard"))
        contenuto = response.content.decode()

        self.assertLess(
            contenuto.index(self.gara.nome),
            contenuto.index(gara_iscritta.nome),
        )

    def test_staff_can_create_a_race_from_django_admin(self):
        staff = User.objects.create_superuser(
            username="staff_gare",
            email="staff@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)

        response = self.client.post(
            reverse("admin:anagrafica_gara_add"),
            {
                "nome": "Gara creata dallo staff",
                "luogo": "Piscina",
                "data_gara": (self.oggi + timedelta(days=40)).isoformat(),
                "termine_iscrizioni": (self.oggi + timedelta(days=30)).isoformat(),
                "termine_disiscrizione": (self.oggi + timedelta(days=20)).isoformat(),
                "prezzo": "35.00",
                "discipline": ["DYN", "STA", "FIM"],
                "pubblicata": "on",
                "_save": "Salva",
            },
        )

        self.assertEqual(response.status_code, 302)
        gara = Gara.objects.get(nome="Gara creata dallo staff")
        self.assertEqual(set(gara.discipline), {"DYN", "STA", "FIM"})

    def test_staff_can_add_an_athlete_to_a_race_from_django_admin(self):
        staff = User.objects.create_superuser(
            username="staff_iscrizioni",
            email="staff-iscrizioni@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)

        response = self.client.post(
            reverse("admin:anagrafica_iscrizionegara_add"),
            {
                "gara": str(self.gara.pk),
                "socio": str(self.socio.pk),
                "sconto_importo": "0.00",
                "sconto_percentuale": "0.00",
                "nota_sconto": "",
                "dichiarazioni-TOTAL_FORMS": "1",
                "dichiarazioni-INITIAL_FORMS": "0",
                "dichiarazioni-MIN_NUM_FORMS": "1",
                "dichiarazioni-MAX_NUM_FORMS": "1",
                "dichiarazioni-0-disciplina": "DYN",
                "dichiarazioni-0-distanza_m": "100",
                "dichiarazioni-0-profondita_m": "",
                "dichiarazioni-0-tempo": "00:03:00",
                "risultati-TOTAL_FORMS": "0",
                "risultati-INITIAL_FORMS": "0",
                "risultati-MIN_NUM_FORMS": "0",
                "risultati-MAX_NUM_FORMS": "1000",
                "pagamenti-TOTAL_FORMS": "0",
                "pagamenti-INITIAL_FORMS": "0",
                "pagamenti-MIN_NUM_FORMS": "0",
                "pagamenti-MAX_NUM_FORMS": "1000",
                "_save": "Salva",
            },
        )

        self.assertEqual(response.status_code, 302)
        iscrizione = IscrizioneGara.objects.get(socio=self.socio, gara=self.gara)
        self.assertEqual(iscrizione.stato, "IN_ATTESA")
        self.assertEqual(iscrizione.dichiarazioni.count(), 1)
        dichiarazione = iscrizione.dichiarazioni.get()
        self.assertEqual(dichiarazione.disciplina, "DYN")
        self.assertEqual(str(dichiarazione.distanza_m), "100.00")
        self.assertEqual(dichiarazione.tempo, timedelta(minutes=3))

    def test_staff_can_open_existing_enrollment_with_readonly_declaration(self):
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
        )
        DichiarazioneGara.objects.create(
            iscrizione=iscrizione,
            disciplina="DYN",
            distanza_m="100",
            tempo=timedelta(minutes=3),
        )
        staff = User.objects.create_superuser(
            username="staff_visualizza_iscrizione",
            email="staff-visualizza@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)

        response = self.client.get(
            reverse("admin:anagrafica_iscrizionegara_change", args=(iscrizione.pk,))
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "DYN")

    def test_staff_cannot_add_a_declaration_for_a_discipline_not_offered(self):
        gara_solo_dyn = self.crea_gara(
            nome="Gara solo DYN",
            discipline=["DYN"],
        )
        staff = User.objects.create_superuser(
            username="staff_disciplina",
            email="staff-disciplina@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)

        response = self.client.post(
            reverse("admin:anagrafica_iscrizionegara_add"),
            {
                "gara": str(gara_solo_dyn.pk),
                "socio": str(self.socio.pk),
                "dichiarazioni-TOTAL_FORMS": "1",
                "dichiarazioni-INITIAL_FORMS": "0",
                "dichiarazioni-MIN_NUM_FORMS": "1",
                "dichiarazioni-MAX_NUM_FORMS": "1",
                "dichiarazioni-0-disciplina": "STA",
                "dichiarazioni-0-tempo": "00:03:00",
                "risultati-TOTAL_FORMS": "0",
                "risultati-INITIAL_FORMS": "0",
                "risultati-MIN_NUM_FORMS": "0",
                "risultati-MAX_NUM_FORMS": "1000",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(IscrizioneGara.objects.filter(gara=gara_solo_dyn).exists())

    def test_staff_must_provide_required_declaration_values(self):
        staff = User.objects.create_superuser(
            username="staff_dichiarazione",
            email="staff-dichiarazione@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)

        response = self.client.post(
            reverse("admin:anagrafica_iscrizionegara_add"),
            {
                "gara": str(self.gara.pk),
                "socio": str(self.socio.pk),
                "dichiarazioni-TOTAL_FORMS": "1",
                "dichiarazioni-INITIAL_FORMS": "0",
                "dichiarazioni-MIN_NUM_FORMS": "1",
                "dichiarazioni-MAX_NUM_FORMS": "1",
                "dichiarazioni-0-disciplina": "DYN",
                "dichiarazioni-0-distanza_m": "",
                "dichiarazioni-0-profondita_m": "",
                "dichiarazioni-0-tempo": "",
                "risultati-TOTAL_FORMS": "0",
                "risultati-INITIAL_FORMS": "0",
                "risultati-MIN_NUM_FORMS": "0",
                "risultati-MAX_NUM_FORMS": "1000",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(IscrizioneGara.objects.filter(gara=self.gara).exists())

    def test_member_submits_one_required_declaration_for_one_selected_discipline(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("richiedi_iscrizione_gara", args=(self.gara.pk,)),
            {
                "disciplina": "CNF",
                "distanza_DYN": "100",
                "tempo_DYN": "00:03:00",
                "tempo_STA": "00:04:30",
                "profondita_CNF": "40",
                "tempo_CNF": "00:02:00",
            },
        )

        self.assertRedirects(response, reverse("dashboard"))
        iscrizione = IscrizioneGara.objects.get(socio=self.socio, gara=self.gara)
        self.assertEqual(iscrizione.stato, "IN_ATTESA")
        self.assertEqual(iscrizione.dichiarazioni.count(), 1)
        dichiarazione_cnf = iscrizione.dichiarazioni.get(disciplina="CNF")
        self.assertEqual(str(dichiarazione_cnf.profondita_m), "40.00")
        self.assertEqual(dichiarazione_cnf.tempo, timedelta(minutes=2))
        self.assertEqual(len(mail.outbox), 0)

    def test_member_can_cancel_race_registration_by_the_deadline(self):
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
            stato="ISCRITTO",
        )
        self.gara.termine_disiscrizione = self.oggi
        self.gara.save(update_fields=("termine_disiscrizione",))
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("annulla_iscrizione", args=("gara", iscrizione.pk))
        )

        self.assertRedirects(response, reverse("dashboard"))
        iscrizione.refresh_from_db()
        self.assertEqual(iscrizione.stato, "ANNULLATA")
        self.assertIsNotNone(iscrizione.annullata_il)

    def test_member_can_edit_declaration_while_enrollment_is_pending(self):
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
        )
        dichiarazione = DichiarazioneGara.objects.create(
            iscrizione=iscrizione,
            disciplina="DYN",
            distanza_m="100",
            tempo=timedelta(minutes=3),
        )
        dichiarazione.refresh_from_db()
        self.client.force_login(self.user)
        url = reverse("modifica_dichiarazione_gara", args=(iscrizione.pk,))

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Salva modifiche")
        self.assertEqual(response.context["form"]["disciplina"].value(), "DYN")
        self.assertEqual(
            response.context["form"]["distanza_DYN"].value(),
            dichiarazione.distanza_m,
        )
        self.assertContains(
            self.client.get(reverse("dashboard")),
            reverse("modifica_dichiarazione_gara", args=(iscrizione.pk,)),
        )

        response = self.client.post(
            url,
            {
                "disciplina": "DYN",
                "distanza_DYN": "125.5",
                "tempo_DYN": "00:03:30",
            },
        )

        self.assertRedirects(response, reverse("dashboard"))
        iscrizione.refresh_from_db()
        dichiarazione.refresh_from_db()
        self.assertEqual(iscrizione.stato, "IN_ATTESA")
        self.assertEqual(iscrizione.dichiarazioni.count(), 1)
        self.assertEqual(str(dichiarazione.distanza_m), "125.50")
        self.assertEqual(dichiarazione.tempo, timedelta(minutes=3, seconds=30))

        response = self.client.post(
            url,
            {
                "disciplina": "CNF",
                "profondita_CNF": "42",
                "tempo_CNF": "00:02:45",
            },
        )

        self.assertRedirects(response, reverse("dashboard"))
        self.assertEqual(iscrizione.dichiarazioni.count(), 1)
        dichiarazione_cnf = iscrizione.dichiarazioni.get()
        self.assertEqual(dichiarazione_cnf.disciplina, "CNF")
        self.assertEqual(str(dichiarazione_cnf.profondita_m), "42.00")
        self.assertEqual(dichiarazione_cnf.tempo, timedelta(minutes=2, seconds=45))

    def test_declaration_edit_is_blocked_after_confirmation_or_registration_deadline(self):
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
        )
        self.client.force_login(self.user)
        url = reverse("modifica_dichiarazione_gara", args=(iscrizione.pk,))

        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertContains(
            self.client.get(reverse("dashboard")),
            reverse("modifica_dichiarazione_gara", args=(iscrizione.pk,)),
        )

        iscrizione.stato = "ISCRITTO"
        iscrizione.save(update_fields=("stato",))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(
            self.client.get(reverse("dashboard")),
            reverse("modifica_dichiarazione_gara", args=(iscrizione.pk,)),
        )

        iscrizione.stato = "IN_ATTESA"
        iscrizione.save(update_fields=("stato",))
        self.gara.termine_iscrizioni = self.oggi
        self.gara.save(update_fields=("termine_iscrizioni",))
        self.assertEqual(self.client.get(url).status_code, 200)

        self.gara.termine_iscrizioni = self.oggi - timedelta(days=1)
        self.gara.save(update_fields=("termine_iscrizioni",))
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_invalid_declarations_do_not_create_an_enrollment(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("richiedi_iscrizione_gara", args=(self.gara.pk,)),
            {"disciplina": "DYN", "tempo_DYN": "00:04:30"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(IscrizioneGara.objects.exists())

        gara_solo_dyn = self.crea_gara(
            nome="Gara solo DYN",
            discipline=["DYN"],
        )
        response = self.client.post(
            reverse("richiedi_iscrizione_gara", args=(gara_solo_dyn.pk,)),
            {
                "disciplina": "STA",
                "tempo_STA": "00:04:30",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(IscrizioneGara.objects.exists())

    def test_inactive_member_cannot_enroll(self):
        self.client.force_login(self.user)
        self.socio.stato = "SOSPESO"
        self.socio.save(update_fields=("stato",))

        response = self.client.post(
            reverse("richiedi_iscrizione_gara", args=(self.gara.pk,)),
            {},
        )

        self.assertRedirects(response, reverse("dashboard"))
        self.assertFalse(IscrizioneGara.objects.exists())

    def test_closed_registration_cannot_enroll(self):
        self.client.force_login(self.user)
        gara_chiusa = self.crea_gara(
            nome="Gara chiusa",
            termine_iscrizioni=self.oggi - timedelta(days=1),
        )

        response = self.client.get(
            reverse("richiedi_iscrizione_gara", args=(gara_chiusa.pk,))
        )

        self.assertRedirects(response, reverse("dashboard"))
        self.assertFalse(IscrizioneGara.objects.exists())

    def test_certificate_must_cover_race_date_for_registration(self):
        self.client.force_login(self.user)
        self.socio.scadenza_certificato_medico = self.gara.data_gara - timedelta(days=1)
        self.socio.save(update_fields=("scadenza_certificato_medico",))

        dashboard = self.client.get(reverse("dashboard"))
        self.assertContains(dashboard, "Certificato medico mancante o non valido")
        self.assertNotContains(
            dashboard,
            reverse("richiedi_iscrizione_gara", args=(self.gara.pk,)),
        )

        response = self.client.post(
            reverse("richiedi_iscrizione_gara", args=(self.gara.pk,)),
            {},
        )

        self.assertRedirects(response, reverse("dashboard"))
        self.assertFalse(IscrizioneGara.objects.exists())

        self.socio.scadenza_certificato_medico = self.gara.data_gara
        self.socio.save(update_fields=("scadenza_certificato_medico",))
        response = self.client.get(
            reverse("richiedi_iscrizione_gara", args=(self.gara.pk,))
        )
        self.assertEqual(response.status_code, 200)

    def test_admin_confirmation_sends_email_only_once(self):
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
        )
        model_admin = admin.site._registry[IscrizioneGara]
        request = RequestFactory().post("/admin/")

        with patch.object(model_admin, "message_user"):
            model_admin.conferma_iscrizioni(
                request,
                IscrizioneGara.objects.filter(pk=iscrizione.pk),
            )

        iscrizione.refresh_from_db()
        self.assertEqual(iscrizione.stato, "ISCRITTO")
        self.assertIsNotNone(iscrizione.confermata_il)
        self.assertIsNotNone(iscrizione.email_conferma_inviata_il)
        self.assertEqual(mail.outbox[0].to, ["atleta@example.com"])
        self.assertIn(self.gara.nome, mail.outbox[0].subject)
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("dashboard")), "Iscritto")

        with patch.object(model_admin, "message_user"):
            model_admin.conferma_iscrizioni(
                request,
                IscrizioneGara.objects.filter(pk=iscrizione.pk),
            )
        self.assertEqual(len(mail.outbox), 1)

    @patch("anagrafica.gare.send_mail", return_value=0)
    def test_failed_confirmation_email_can_be_retried(self, send_mail_mock):
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
        )

        modificata, email_inviata = conferma_iscrizione_gara(iscrizione)

        self.assertTrue(modificata)
        self.assertFalse(email_inviata)
        iscrizione.refresh_from_db()
        self.assertEqual(iscrizione.stato, "ISCRITTO")
        self.assertIsNone(iscrizione.email_conferma_inviata_il)
        send_mail_mock.assert_called_once()

        with patch("anagrafica.gare.send_mail", return_value=1):
            self.assertTrue(invia_email_conferma_gara(iscrizione))
        iscrizione.refresh_from_db()
        self.assertIsNotNone(iscrizione.email_conferma_inviata_il)

    def test_admin_cannot_confirm_registration_with_expired_certificate(self):
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
        )
        self.socio.scadenza_certificato_medico = self.gara.data_gara - timedelta(days=1)
        self.socio.save(update_fields=("scadenza_certificato_medico",))
        model_admin = admin.site._registry[IscrizioneGara]

        with patch.object(model_admin, "message_user"):
            model_admin.conferma_iscrizioni(
                RequestFactory().post("/admin/"),
                IscrizioneGara.objects.filter(pk=iscrizione.pk),
            )

        iscrizione.refresh_from_db()
        self.assertEqual(iscrizione.stato, "IN_ATTESA")
        self.assertFalse(model_admin.certificato_valido_alla_gara(iscrizione))
        self.assertEqual(len(mail.outbox), 0)

    def test_retry_action_does_not_resend_confirmed_email(self):
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
            stato="ISCRITTO",
            confermata_il=timezone.now(),
            email_conferma_inviata_il=timezone.now(),
        )
        model_admin = admin.site._registry[IscrizioneGara]

        with (
            patch.object(model_admin, "message_user"),
            patch("anagrafica.admin.invia_email_conferma_gara") as invia_email,
        ):
            model_admin.reinvia_email_conferme(
                RequestFactory().post("/admin/"),
                IscrizioneGara.objects.filter(pk=iscrizione.pk),
            )

        invia_email.assert_not_called()
        self.assertEqual(len(mail.outbox), 0)

    def test_results_are_unavailable_before_race_or_before_confirmation(self):
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
            stato="IN_ATTESA",
        )
        self.client.force_login(self.user)
        url = reverse("modifica_risultati_gara", args=(iscrizione.pk,))
        self.assertEqual(self.client.get(url).status_code, 404)

        iscrizione.stato = "ISCRITTO"
        iscrizione.save(update_fields=("stato",))
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_member_can_add_and_edit_results_only_for_past_confirmed_races(self):
        self.gara.data_gara = self.oggi
        self.gara.termine_iscrizioni = self.oggi - timedelta(days=5)
        self.gara.save()
        iscrizione = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=self.gara,
            stato="ISCRITTO",
            confermata_il=timezone.now(),
        )
        DichiarazioneGara.objects.create(
            iscrizione=iscrizione,
            disciplina="DYN",
            distanza_m="100",
            tempo=timedelta(minutes=3),
        )
        self.client.force_login(self.user)
        url = reverse("modifica_risultati_gara", args=(iscrizione.pk,))
        dati = {
            "distanza_DYN": "112.5",
            "tempo_DYN": "00:02:30",
        }

        response = self.client.post(url, dati)

        self.assertRedirects(response, reverse("dashboard"))
        self.assertEqual(iscrizione.risultati.count(), 1)
        risultato_dyn = iscrizione.risultati.get(disciplina="DYN")
        self.assertEqual(str(risultato_dyn.distanza_m), "112.50")
        self.assertEqual(risultato_dyn.tempo, timedelta(minutes=2, seconds=30))
        dashboard = self.client.get(reverse("dashboard"))
        self.assertContains(dashboard, "Storico gare e prestazioni")
        self.assertContains(dashboard, "DYN - apnea dinamica con pinne")

        dati["distanza_DYN"] = "115"
        self.client.post(url, dati)
        risultato_dyn.refresh_from_db()
        self.assertEqual(str(risultato_dyn.distanza_m), "115.00")

        altro_user = User.objects.create_user(username="altro_atleta")
        Socio.objects.create(
            user=altro_user,
            codice_fiscale="ALTROATLETA00001",
            data_nascita=date(1991, 1, 1),
            stato="ATTIVO",
        )
        self.client.force_login(altro_user)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_dashboard_compares_declared_and_achieved_performances_and_shows_charts(self):
        gare = [
            (
                self.crea_gara(
                    nome="Gara più vecchia",
                    data_gara=self.oggi - timedelta(days=60),
                    termine_iscrizioni=self.oggi - timedelta(days=70),
                ),
                "100",
                "110",
                timedelta(minutes=3),
                timedelta(minutes=2, seconds=50),
            ),
            (
                self.crea_gara(
                    nome="Gara recente",
                    data_gara=self.oggi - timedelta(days=30),
                    termine_iscrizioni=self.oggi - timedelta(days=40),
                ),
                "120",
                "125",
                timedelta(minutes=4),
                timedelta(minutes=3, seconds=45),
            ),
        ]
        for gara, distanza_dichiarata, distanza_realizzata, tempo_dichiarato, tempo_realizzato in gare:
            iscrizione = IscrizioneGara.objects.create(
                socio=self.socio,
                gara=gara,
                stato="ISCRITTO",
                confermata_il=timezone.now(),
            )
            DichiarazioneGara.objects.create(
                iscrizione=iscrizione,
                disciplina="DYN",
                distanza_m=distanza_dichiarata,
                tempo=tempo_dichiarato,
            )
            RisultatoGara.objects.create(
                iscrizione=iscrizione,
                disciplina="DYN",
                distanza_m=distanza_realizzata,
                tempo=tempo_realizzato,
            )

        gara_senza_risultato = self.crea_gara(
            nome="Gara senza risultato",
            data_gara=self.oggi - timedelta(days=10),
            termine_iscrizioni=self.oggi - timedelta(days=20),
        )
        iscrizione_senza_risultato = IscrizioneGara.objects.create(
            socio=self.socio,
            gara=gara_senza_risultato,
            stato="ISCRITTO",
            confermata_il=timezone.now(),
        )
        DichiarazioneGara.objects.create(
            iscrizione=iscrizione_senza_risultato,
            disciplina="DYN",
            distanza_m="130",
            tempo=timedelta(minutes=4, seconds=30),
        )

        self.client.force_login(self.user)
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Distanza dichiarata")
        self.assertContains(response, "Distanza realizzata")
        self.assertContains(response, "130")
        self.assertContains(response, "Non inserito")
        self.assertContains(response, "Andamento delle prestazioni")
        self.assertContains(response, "Gara più vecchia: dichiarato 100")
        self.assertContains(response, "Gara più vecchia: realizzato 110")
        self.assertEqual(len(response.context["grafici_performance"]), 2)
        grafico_distanza = next(
            grafico
            for grafico in response.context["grafici_performance"]
            if grafico["titolo"] == "DYN - apnea dinamica con pinne — Distanza (m)"
        )
        self.assertEqual(
            [punto["x"] for punto in grafico_distanza["dichiarati"]],
            [58.0, 622.0],
        )


class ConsensoSocioAdminTests(TestCase):
    def test_administrator_can_view_all_consents_in_read_only_changelist(self):
        admin_user = User.objects.create_superuser(
            username="admin_consensi",
            email="admin@example.com",
            password="StrongPass!4831",
        )
        socio_user = User.objects.create_user(username="socio_consenso")
        socio = Socio.objects.create(
            user=socio_user,
            codice_fiscale="ADMINCONSENSO000",
            data_nascita=timezone.localdate() - timedelta(days=365 * 30),
        )
        ConsensoSocio.objects.create(
            socio=socio,
            tipo="PRIVACY",
            versione_modulo="1.0",
            accettato_il=timezone.now(),
            indirizzo_ip="127.0.0.1",
        )
        self.client.force_login(admin_user)

        response = self.client.get(
            reverse("admin:anagrafica_consensosocio_changelist")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "socio_consenso")
        self.assertContains(response, "PRIVACY")
        self.assertContains(response, "1.0")
        self.assertContains(response, "127.0.0.1")


@override_settings(DOCUMENTI_CONSENSO=DOCUMENTI_CONSENSO_TEST)
class IscrizioniAttivitaTests(TestCase):
    def setUp(self):
        self.oggi = timezone.localdate()
        self.user = User.objects.create_user(username="socio_attivita")
        self.socio = Socio.objects.create(
            user=self.user,
            codice_fiscale="ISCRIZIONECORSO",
            data_nascita=self.oggi - timedelta(days=365 * 30),
            stato="ATTIVO",
        )
        ConsensoSocio.objects.bulk_create(
            [
                ConsensoSocio(
                    socio=self.socio,
                    tipo=tipo,
                    versione_modulo=DOCUMENTI_CONSENSO_TEST[chiave]["versione"],
                    accettato_il=timezone.now(),
                )
                for tipo, chiave, _ in TIPI_CONSENSO
            ]
        )
        self.corso = Corso.objects.create(
            nome="Corso iscrizioni",
            descrizione="Corso di prova",
        )
        self.edizione = EdizioneCorso.objects.create(
            corso=self.corso,
            data_inizio=self.oggi + timedelta(days=10),
            data_fine=self.oggi + timedelta(days=12),
            termine_iscrizioni=self.oggi + timedelta(days=5),
            termine_disiscrizione=self.oggi,
            posti_massimi=2,
            prezzo="100.00",
        )
        self.attivita = Attivita.objects.create(
            nome="Uscita al lago",
            tipo="USCITA_LAGO",
            data=self.oggi + timedelta(days=5),
            luogo="Lago di Garda",
            termine_iscrizioni=self.oggi + timedelta(days=3),
            termine_disiscrizione=self.oggi + timedelta(days=2),
        )
        self.client.force_login(self.user)

    def test_member_can_enroll_in_and_cancel_course_by_the_deadline(self):
        response = self.client.post(
            reverse("richiedi_iscrizione_corso", args=(self.edizione.pk,))
        )

        self.assertRedirects(response, reverse("dashboard"))
        iscrizione = IscrizioneCorso.objects.get(
            socio=self.socio,
            edizione=self.edizione,
        )
        self.assertEqual(iscrizione.stato, "ATTIVA")

        response = self.client.post(
            reverse(
                "annulla_iscrizione",
                args=("corso", iscrizione.pk),
            )
        )

        self.assertRedirects(response, reverse("dashboard"))
        iscrizione.refresh_from_db()
        self.assertEqual(iscrizione.stato, "ANNULLATA")
        self.assertIsNotNone(iscrizione.annullata_il)

    def test_activity_registration_and_cancellation_are_available_to_members(self):
        response_dashboard = self.client.get(reverse("dashboard"))
        self.assertContains(response_dashboard, "Uscita al lago")
        self.assertContains(response_dashboard, "Lago di Garda")
        self.assertNotContains(
            response_dashboard,
            "Entro questa data puoi annullare e chiedere il rimborso della caparra",
        )

        self.attivita.caparra = "0.00"
        self.attivita.save(update_fields=("caparra",))
        response_dashboard = self.client.get(reverse("dashboard"))
        self.assertNotContains(
            response_dashboard,
            "Entro questa data puoi annullare e chiedere il rimborso della caparra",
        )

        self.attivita.caparra = "10.00"
        self.attivita.save(update_fields=("caparra",))
        response_dashboard = self.client.get(reverse("dashboard"))
        self.assertContains(
            response_dashboard,
            "Entro questa data puoi annullare e chiedere il rimborso della caparra",
        )

        response = self.client.post(
            reverse(
                "richiedi_iscrizione_attivita",
                args=(self.attivita.pk,),
            )
        )

        self.assertRedirects(response, reverse("dashboard"))
        iscrizione = IscrizioneAttivita.objects.get(
            socio=self.socio,
            attivita=self.attivita,
        )
        response = self.client.post(
            reverse("annulla_iscrizione", args=("attivita", iscrizione.pk))
        )

        self.assertRedirects(response, reverse("dashboard"))
        iscrizione.refresh_from_db()
        self.assertEqual(iscrizione.stato, "ANNULLATA")
        response_dashboard = self.client.get(reverse("dashboard"))
        self.assertContains(response_dashboard, "Iscriviti di nuovo")

        response = self.client.post(
            reverse(
                "richiedi_iscrizione_attivita",
                args=(self.attivita.pk,),
            )
        )
        self.assertRedirects(response, reverse("dashboard"))
        iscrizioni = IscrizioneAttivita.objects.filter(
            socio=self.socio,
            attivita=self.attivita,
        ).order_by("data_iscrizione", "pk")
        self.assertEqual(iscrizioni.count(), 2)
        self.assertEqual(
            list(iscrizioni.values_list("stato", flat=True)),
            ["ANNULLATA", "ATTIVA"],
        )
        self.assertContains(
            self.client.get(reverse("dashboard")),
            "Annulla iscrizione",
        )

    def test_available_courses_and_activities_appear_before_enrolled_ones(self):
        corso_iscritto = Corso.objects.create(
            nome="Corso già frequentato",
            descrizione="Corso in cui il socio è già iscritto",
        )
        edizione_iscritta = EdizioneCorso.objects.create(
            corso=corso_iscritto,
            data_inizio=self.oggi + timedelta(days=1),
            data_fine=self.oggi + timedelta(days=2),
            termine_iscrizioni=self.oggi,
            termine_disiscrizione=self.oggi,
            posti_massimi=2,
            prezzo="50.00",
        )
        IscrizioneCorso.objects.create(
            socio=self.socio,
            edizione=edizione_iscritta,
        )
        IscrizioneAttivita.objects.create(
            socio=self.socio,
            attivita=self.attivita,
        )
        attivita_disponibile = Attivita.objects.create(
            nome="Uscita disponibile più avanti",
            tipo="USCITA_MARE",
            data=self.oggi + timedelta(days=8),
            luogo="Mare",
            termine_iscrizioni=self.oggi + timedelta(days=6),
            termine_disiscrizione=self.oggi + timedelta(days=4),
        )

        response = self.client.get(reverse("dashboard"))
        contenuto = response.content.decode()

        self.assertLess(
            contenuto.index("Corso iscrizioni"),
            contenuto.index("Corso già frequentato"),
        )
        self.assertLess(
            contenuto.index(attivita_disponibile.nome),
            contenuto.index(self.attivita.nome),
        )

    def test_activity_cannot_be_rejoined_after_registration_deadline(self):
        iscrizione = IscrizioneAttivita.objects.create(
            socio=self.socio,
            attivita=self.attivita,
            stato="ANNULLATA",
            annullata_il=timezone.now(),
        )
        self.attivita.termine_iscrizioni = self.oggi - timedelta(days=1)
        self.attivita.save(update_fields=("termine_iscrizioni",))

        response_dashboard = self.client.get(reverse("dashboard"))
        self.assertNotContains(response_dashboard, "Iscriviti di nuovo")
        response = self.client.post(
            reverse(
                "richiedi_iscrizione_attivita",
                args=(self.attivita.pk,),
            ),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "iscrizioni a questa attività sono chiuse")
        self.assertEqual(
            IscrizioneAttivita.objects.filter(
                socio=self.socio,
                attivita=self.attivita,
            ).count(),
            1,
        )

    def test_cancellation_after_deadline_preserves_active_registration(self):
        iscrizione = IscrizioneAttivita.objects.create(
            socio=self.socio,
            attivita=self.attivita,
        )
        self.attivita.termine_disiscrizione = self.oggi - timedelta(days=1)
        self.attivita.save(update_fields=("termine_disiscrizione",))

        response = self.client.post(
            reverse("annulla_iscrizione", args=("attivita", iscrizione.pk)),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        iscrizione.refresh_from_db()
        self.assertEqual(iscrizione.stato, "ATTIVA")
        self.assertContains(response, "termine per annullare")

    def test_cancelling_subscription_keeps_history_and_clears_active_pointer(self):
        pacchetto = PacchettoAbbonamento.objects.create(nome="Allenamento stagionale")
        abbonamento = StagioneAbbonamento.objects.create(
            pacchetto=pacchetto,
            stagione="2026/2027",
            prezzo="180.00",
            data_inizio=self.oggi,
            data_fine=self.oggi + timedelta(days=100),
            termine_disiscrizione=self.oggi,
        )
        iscrizione = IscrizioneAbbonamento.objects.create(
            socio=self.socio,
            abbonamento=abbonamento,
        )
        self.socio.abbonamento_sottoscritto = abbonamento
        self.socio.save(update_fields=("abbonamento_sottoscritto",))

        response = self.client.post(
            reverse("annulla_iscrizione", args=("abbonamento", iscrizione.pk))
        )

        self.assertRedirects(response, reverse("dashboard"))
        iscrizione.refresh_from_db()
        self.socio.refresh_from_db()
        self.assertEqual(iscrizione.stato, "ANNULLATA")
        self.assertIsNotNone(iscrizione.annullata_il)
        self.assertIsNone(self.socio.abbonamento_sottoscritto)

    def test_staff_can_create_an_outing_in_django_admin(self):
        staff = User.objects.create_superuser(
            username="staff_uscita",
            email="staff@example.com",
            password="StrongPass!4831",
        )
        self.client.force_login(staff)

        response = self.client.post(
            reverse("admin:anagrafica_attivita_add"),
            {
                "nome": "Uscita a Y-40",
                "tipo": "Y40",
                "descrizione": "Giornata in immersione.",
                "data": (self.oggi + timedelta(days=20)).isoformat(),
                "luogo": "Y-40",
                "termine_iscrizioni": (self.oggi + timedelta(days=10)).isoformat(),
                "termine_disiscrizione": (self.oggi + timedelta(days=5)).isoformat(),
                "prezzo": "50.00",
                "caparra": "10.00",
                "pubblicata": "on",
                "_save": "Salva",
            },
        )

        self.assertEqual(response.status_code, 302)
        attivita = Attivita.objects.get(nome="Uscita a Y-40")
        self.assertEqual(attivita.caparra, 10)
