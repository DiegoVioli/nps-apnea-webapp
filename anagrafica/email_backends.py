import base64
import logging
from email.utils import parseaddr
from email.mime.base import MIMEBase

import requests
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail.backends.base import BaseEmailBackend


logger = logging.getLogger(__name__)


class BrevoEmailBackend(BaseEmailBackend):
    api_url = "https://api.brevo.com/v3/smtp/email"
    timeout = 10

    def send_messages(self, email_messages):
        messages = [message for message in email_messages if message.recipients()]
        if not messages:
            return 0

        api_key = settings.BREVO_API_KEY
        if not api_key:
            return self._configuration_error("BREVO_API_KEY is not configured.")

        from_email = settings.DEFAULT_FROM_EMAIL
        if not from_email:
            return self._configuration_error("DEFAULT_FROM_EMAIL is not configured.")

        sender_email = parseaddr(from_email)[1] or from_email
        sender = {
            "name": settings.DEFAULT_FROM_NAME,
            "email": sender_email,
        }

        sent = 0
        for message in messages:
            payload = self._build_payload(message, sender)
            try:
                response = requests.post(
                    self.api_url,
                    json=payload,
                    headers={
                        "accept": "application/json",
                        "api-key": api_key,
                        "content-type": "application/json",
                    },
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                logger.error("Brevo API request failed (%s).", type(exc).__name__)
                if not self.fail_silently:
                    raise
                continue

            if not 200 <= response.status_code < 300:
                response_body = response.text.replace(api_key, "[REDACTED]")
                logger.error(
                    "Brevo API returned HTTP %s: %s",
                    response.status_code,
                    response_body,
                )
                if not self.fail_silently:
                    raise requests.HTTPError(
                        f"Brevo API returned HTTP {response.status_code}: "
                        f"{response_body}",
                        response=response,
                    )
                continue

            sent += 1

        return sent

    def _configuration_error(self, message):
        logger.error(message)
        if self.fail_silently:
            return 0
        raise ImproperlyConfigured(message)

    @classmethod
    def _build_payload(cls, message, sender):
        payload = {
            "sender": sender,
            "to": [cls._format_address(address) for address in message.to],
            "subject": message.subject,
        }

        for field in ("cc", "bcc"):
            recipients = getattr(message, field, None)
            if recipients:
                payload[field] = [
                    cls._format_address(address) for address in recipients
                ]

        reply_to = getattr(message, "reply_to", None)
        if reply_to:
            payload["replyTo"] = cls._format_address(reply_to[0])

        if message.content_subtype == "html":
            payload["htmlContent"] = message.body
        else:
            payload["textContent"] = message.body

        for content, mimetype in getattr(message, "alternatives", ()):
            if mimetype == "text/html":
                payload["htmlContent"] = content
            elif mimetype == "text/plain":
                payload["textContent"] = content

        attachments = [
            cls._format_attachment(attachment)
            for attachment in getattr(message, "attachments", ())
        ]
        if attachments:
            payload["attachment"] = attachments

        return payload

    @staticmethod
    def _format_address(address):
        name, email = parseaddr(address)
        formatted = {"email": email or address}
        if name:
            formatted["name"] = name
        return formatted

    @staticmethod
    def _format_attachment(attachment):
        if isinstance(attachment, MIMEBase):
            name = attachment.get_filename() or "attachment"
            content = attachment.get_payload(decode=True)
            if content is None:
                payload = attachment.get_payload()
                if isinstance(payload, str):
                    content = payload.encode(
                        attachment.get_content_charset() or "utf-8"
                    )
                else:
                    content = attachment.as_bytes()
        else:
            name, content = attachment[:2]
            if isinstance(content, str):
                content = content.encode("utf-8")

        return {
            "name": name or "attachment",
            "content": base64.b64encode(content).decode("ascii"),
        }
