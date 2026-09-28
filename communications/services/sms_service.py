import requests
import logging
from django.conf import settings

logger = logging.getLogger(__name__)

class SMSService:
    def __init__(self):
        self.api_url = settings.SMS_API_URL
        self.api_key = settings.SMS_API_KEY
        self.sender_name = settings.SMS_SENDER_NAME

    def send_welcome_sms(self, tenant, admin_user):
        if not admin_user.phone_number:
            return

        base_url = settings.BASE_URL
        portal_access_url = f"{tenant.subdomain}.{base_url}/tenant-admin/"
        raw_password = getattr(admin_user, '_raw_password', None)

        message = (
            f"Welcome to {settings.PLATFORM_NAME}!\n\n"
            f"Login: {admin_user.email}\n"
            f"Access: {portal_access_url}\n"
            f"Password: {raw_password}\n\n"
            f"For help, contact {settings.SUPPORT_EMAIL}"
        )

        self._send_sms(admin_user.phone_number, message)

    def _send_sms(self, phone_number, message):
        payload = {
            "mobile": phone_number,
            "response_type": "json",
            "sender_name": self.sender_name,
            "service_id": 0,
            "message": message
        }

        headers = {
            "h_api_key": self.api_key,
            "Content-Type": "application/json"
        }

        try:
            response = requests.post(self.api_url, json=payload, headers=headers)
            response.raise_for_status()
            result = response.json()
            logger.info(f"SMS sent successfully: {result}")
            return result
        except requests.RequestException as e:
            logger.error(f"Failed to send SMS: {e}")
            raise
