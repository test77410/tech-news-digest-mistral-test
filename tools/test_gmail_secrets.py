#!/usr/bin/env python3
"""Verify Gmail API OAuth credentials locally BEFORE storing them in Mistral.

Run:  python3 tools/test_gmail_secrets.py
Paste the three values exactly as you stored (or plan to store) them in
Mistral Secrets. Prints SUCCESS or Google's exact error message.
"""

import json
import urllib.parse
import urllib.request

def main() -> None:
    client_id = input("Client ID: ").strip()
    client_secret = input("Client secret: ").strip()
    refresh_token = input("Refresh token: ").strip()

    print()
    print(f"Client ID length:      {len(client_id)}")
    print(f"Client secret length:  {len(client_secret)}")
    print(f"Refresh token length:  {len(refresh_token)}")
    print()

    data = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode()

    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token", data=data, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.load(resp)
    except urllib.error.HTTPError as exc:
        print(f"FAILURE (HTTP {exc.code}):")
        print(exc.read().decode())
        print()
        print("Checklist:")
        print("  - 'invalid_client': the Client secret is wrong for this Client ID,")
        print("    or has a typo/extra space. Copy it again from Google Cloud Console")
        print("    > APIs & Services > Credentials > your OAuth client.")
        print("  - 'invalid_grant': the Client ID/secret pair is fine but the refresh")
        print("    token is wrong or expired - re-run tools/gmail_setup.py.")
        return

    print("SUCCESS! Access token obtained:")
    print(f"  {body['access_token'][:20]}...")
    print()
    print("These three values are valid - store them in Mistral Secrets:")
    print("  gmail_client_id, gmail_client_secret (or gmail_client_secret_2),")
    print("  gmail_refresh_token")


if __name__ == "__main__":
    main()
