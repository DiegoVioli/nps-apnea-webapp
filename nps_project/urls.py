"""
URL configuration for nps_project project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import path
from django.contrib.auth import views as auth_views # Importiamo le view di auth
from anagrafica.api import (
    api_candidati_promemoria,
    api_registra_promemoria_inviati,
)
from anagrafica.views import (
    consensi_socio,
    crediti_soci,
    dashboard,
    conferma_cambio_email,
    healthz,
    homepage,
    annulla_iscrizione,
    modifica_dichiarazione_gara,
    modifica_risultati_gara,
    modifica_scadenza_certificato,
    pagina_staff_certificati,
    profilo_socio,
    richiesta_informazioni,
    richiesta_informazioni_confermata,
    registrazione_socio,
    richiedi_iscrizione_attivita,
    richiedi_iscrizione_corso,
    richiedi_iscrizione_gara,
    saldi_da_incassare,
    sottoscrivi_abbonamento,
)
from anagrafica.forms import SocioLoginForm


urlpatterns = [
    path('admin/', admin.site.urls),
    path('', homepage, name='homepage'), 
    path('registrazione/', registrazione_socio, name='registrazione'),
    path('consensi/', consensi_socio, name='consensi'),
    path(
        'richiedi-informazioni/<str:tipo>/<int:attivita_id>/',
        richiesta_informazioni,
        name='richiesta_informazioni',
    ),
    path(
        'richiesta-informazioni/confermata/',
        richiesta_informazioni_confermata,
        name='richiesta_informazioni_confermata',
    ),

    path('dashboard/', dashboard, name='dashboard'),
    path('profilo/', profilo_socio, name='profilo'),
    path(
        'profilo/email/conferma/<str:token>/',
        conferma_cambio_email,
        name='conferma_cambio_email',
    ),
    path(
        "iscrizioni/<str:tipo>/<int:iscrizione_id>/annulla/",
        annulla_iscrizione,
        name="annulla_iscrizione",
    ),
    path(
        "corsi/<int:edizione_id>/iscrizione/",
        richiedi_iscrizione_corso,
        name="richiedi_iscrizione_corso",
    ),
    path(
        "attivita/<int:attivita_id>/iscrizione/",
        richiedi_iscrizione_attivita,
        name="richiedi_iscrizione_attivita",
    ),
    path(
        "gare/<int:gara_id>/iscrizione/",
        richiedi_iscrizione_gara,
        name="richiedi_iscrizione_gara",
    ),
    path(
        "gare/iscrizioni/<int:iscrizione_id>/dichiarazione/",
        modifica_dichiarazione_gara,
        name="modifica_dichiarazione_gara",
    ),
    path(
        "gare/iscrizioni/<int:iscrizione_id>/risultati/",
        modifica_risultati_gara,
        name="modifica_risultati_gara",
    ),
    path(
        'staff/certificati/',
        pagina_staff_certificati,
        name='pagina_staff_certificati',
    ),
    path(
        'staff/saldi-da-incassare/',
        saldi_da_incassare,
        name='saldi_da_incassare',
    ),
    path('crediti/', crediti_soci, name='crediti_soci'),
    path(
        'staff/certificati/<int:socio_id>/modifica/',
        modifica_scadenza_certificato,
        name='modifica_scadenza_certificato',
    ),
    path(
        'api/v1/promemoria/candidati/',
        api_candidati_promemoria,
        name='api_candidati_promemoria',
    ),
    path(
        'api/v1/promemoria/inviati/',
        api_registra_promemoria_inviati,
        name='api_registra_promemoria_inviati',
    ),
    path(
        'login/',
        auth_views.LoginView.as_view(
            template_name='login.html',
            authentication_form=SocioLoginForm,
        ),
        name='login',
    ),
    path(
        'password-reset/',
        auth_views.PasswordResetView.as_view(
            template_name='password_reset/form.html',
            email_template_name='password_reset/email.txt',
            html_email_template_name='password_reset/email.html',
            subject_template_name='password_reset/subject.txt',
            success_url='/password-reset/confermata/',
        ),
        name='password_reset',
    ),
    path(
        'password-reset/confermata/',
        auth_views.PasswordResetDoneView.as_view(
            template_name='password_reset/done.html',
        ),
        name='password_reset_done',
    ),
    path(
        'password-reset/<uidb64>/<token>/',
        auth_views.PasswordResetConfirmView.as_view(
            template_name='password_reset/confirm.html',
            success_url='/password-reset/completata/',
        ),
        name='password_reset_confirm',
    ),
    path(
        'password-reset/completata/',
        auth_views.PasswordResetCompleteView.as_view(
            template_name='password_reset/complete.html',
        ),
        name='password_reset_complete',
    ),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),

        # NUOVO URL PER LA SOTTOSCRIZIONE
    path('sottoscrivi/abbonamento/<int:abbonamento_id>/', sottoscrivi_abbonamento, name='sottoscrivi_abbonamento'),
    path("healthz/", healthz, name="healthz"),
]