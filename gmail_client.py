"""Gmail OAuth client for fetching Amazon order confirmation emails."""

import base64
import os
from datetime import datetime, timedelta
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CREDENTIALS_FILE = "credentials/gmail_credentials.json"
TOKEN_FILE = "credentials/gmail_token.json"

# Amazon sends order confirmations from this address
AMAZON_SENDER = "auto-confirm@amazon.com"


def _get_gmail_service():
    """Authenticate and return a Gmail API service instance."""
    creds: Optional[Credentials] = None

    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                raise FileNotFoundError(
                    f"Gmail credentials not found at {CREDENTIALS_FILE}.\n"
                    "Download OAuth 2.0 credentials from Google Cloud Console:\n"
                    "  https://console.cloud.google.com/apis/credentials\n"
                    "Enable the Gmail API and create Desktop app credentials."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        os.makedirs("credentials", exist_ok=True)
        with open(TOKEN_FILE, "w") as f:
            f.write(creds.to_json())

    return build("gmail", "v1", credentials=creds)


def _decode_body(payload: dict) -> str:
    """Recursively extract HTML body from a Gmail message payload."""
    mime_type = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data", "")

    if mime_type == "text/html" and body_data:
        return base64.urlsafe_b64decode(body_data).decode("utf-8", errors="replace")

    # Walk multipart parts
    for part in payload.get("parts", []):
        result = _decode_body(part)
        if result:
            return result

    return ""


def fetch_amazon_orders(days_back: int = 30) -> list[dict]:
    """
    Fetch Amazon order confirmation emails from Gmail.

    Returns a list of dicts:
        {message_id, date (datetime), subject, html_body}
    """
    service = _get_gmail_service()

    after_date = (datetime.now() - timedelta(days=days_back)).strftime("%Y/%m/%d")
    query = f"from:{AMAZON_SENDER} subject:\"Your Amazon.com order\" after:{after_date}"

    results = service.users().messages().list(userId="me", q=query, maxResults=200).execute()
    messages = results.get("messages", [])

    emails = []
    for msg_ref in messages:
        msg = service.users().messages().get(
            userId="me",
            id=msg_ref["id"],
            format="full",
        ).execute()

        payload = msg.get("payload", {})
        headers = {h["name"]: h["value"] for h in payload.get("headers", [])}

        subject = headers.get("Subject", "")
        date_str = headers.get("Date", "")

        # Parse date — Gmail internal timestamp is more reliable
        internal_date_ms = int(msg.get("internalDate", 0))
        email_date = datetime.fromtimestamp(internal_date_ms / 1000)

        html_body = _decode_body(payload)

        emails.append({
            "message_id": msg_ref["id"],
            "date": email_date,
            "subject": subject,
            "html_body": html_body,
        })

    return emails
