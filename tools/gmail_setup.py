"""One-time Gmail OAuth setup for the tech news digest workflow.

Run this on your own machine (it opens a browser and a local redirect server):

    python3 tools/gmail_setup.py

Prerequisites (one-time, in Google Cloud Console):
  1. Create a project at https://console.cloud.google.com/
  2. APIs & Services -> Library -> enable "Gmail API"
  3. APIs & Services -> OAuth consent screen -> External -> add your Gmail
     address as a test user
  4. APIs & Services -> Credentials -> Create credentials -> OAuth client ID
     -> Application type: Desktop app -> copy the Client ID and Client secret

The script prints a refresh token. Store it together with the client ID and
client secret as workspace secrets in Mistral Studio:

    gmail_client_id      = <client id>
    gmail_client_secret  = <client secret>
    gmail_refresh_token  = <refresh token printed here>

then bind them (plus the existing gmail_address) to the deployment.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

CLIENT_ID = input("Client ID: ").strip()
CLIENT_SECRET = input("Client secret: ").strip()
PORT = 8765
REDIRECT_URI = f"http://localhost:{PORT}"

auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
    {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/gmail.send",
        "access_type": "offline",
        "prompt": "consent",
    }
)

print("\n1. Open this URL in your browser and authorize access:\n")
print(auth_url)
print()

code_holder: dict[str, str] = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        code_holder["code"] = query.get("code", [""])[0]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"You can close this tab and go back to the terminal.")

    def log_message(self, *args) -> None:  # silence request logging
        pass


print(f"2. Waiting for the redirect on http://localhost:{PORT} ...")
server = HTTPServer(("localhost", PORT), Handler)
server.handle_request()
code = code_holder["code"]
if not code:
    raise SystemExit("No authorization code received.")

print("3. Exchanging the code for a refresh token ...")
data = urllib.parse.urlencode(
    {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT_URI,
    }
).encode()
try:
    with urllib.request.urlopen(
        "https://oauth2.googleapis.com/token", data=data
    ) as resp:
        tokens = json.load(resp)
except urllib.error.HTTPError as exc:
    body = exc.read().decode()
    print(f"\nFAILED (HTTP {exc.code}): {body}")
    print()
    print("Checklist:")
    print("  - 'invalid_client': the Client secret you pasted is wrong for this")
    print("    Client ID. Copy it again from Google Cloud Console > APIs & Services")
    print("> Credentials > your OAuth client (the whole GOCSPX-... string).")
    print("  - If you clicked 'Reset secret' earlier, the OLD secret no longer")
    print("    works: only the newest one shown in the console is valid.")
    print("  - Then run this script again.")
    raise SystemExit(1)

refresh = tokens.get("refresh_token")
if not refresh:
    raise SystemExit(f"No refresh token in response: {tokens}")

print("\nDone! Store these three values as workspace secrets in Mistral Studio:\n")
print(f"gmail_client_id     = {CLIENT_ID}")
print(f"gmail_client_secret = {CLIENT_SECRET}")
print(f"gmail_refresh_token = {refresh}")
