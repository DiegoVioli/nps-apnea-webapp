from django.conf import settings
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Stampa la configurazione email e invia un'email di prova."

    def add_arguments(self, parser):
        parser.add_argument("recipient", help="Indirizzo email del destinatario.")

    def handle(self, *args, **options):
        api_key = settings.BREVO_API_KEY
        self.stdout.write(f"EMAIL_BACKEND={settings.EMAIL_BACKEND}")
        self.stdout.write(f"DEFAULT_FROM_EMAIL={settings.DEFAULT_FROM_EMAIL!r}")
        self.stdout.write(f"DEFAULT_FROM_NAME={settings.DEFAULT_FROM_NAME!r}")
        self.stdout.write(f"BREVO_API_KEY_PRESENT={bool(api_key)}")
        if api_key:
            self.stdout.write(f"BREVO_API_KEY_LENGTH={len(api_key)}")

        recipient = options["recipient"]
        sent = EmailMessage(
            subject="Email di prova",
            body="Questa e un'email di prova inviata dalla NPS Apnea.",
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
        ).send(fail_silently=False)

        if sent != 1:
            raise RuntimeError("Il backend email non ha confermato l'invio.")

        self.stdout.write(
            self.style.SUCCESS(f"Email di prova inviata a {recipient}.")
        )
