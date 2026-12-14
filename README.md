# Tech News Digest Workflow

A Mistral Workflows app that fetches the latest tech, AI and crypto news,
summarizes it, renders a short podcast-style audio briefing, and emails both to
your Gmail inbox. It is a **one-shot workflow**: nothing is scheduled — you
trigger a run when you want a digest.

## Pipeline

1. `fetch_news` — pulls stories from TechCrunch, CoinDesk, Cointelegraph,
   BeInCrypto, Ars Technica, The Verge, Wired, Reuters (via Google News) and
   Hacker News (Algolia front page). Filters out personal blogs and
   non-tech items, dedupes, and keeps the last 24 h (topping up with the newest
   stories when the day is quiet).
2. `summarize_news` — a Mistral model ranks the stories and produces the
   structured digest (headline, summary, why it matters) grouped into AI,
   Crypto and Tech.
3. `write_podcast_script` — a ~90-second presenter script for the headlines.
4. `render_audio` — Voxtral TTS (`voxtral-mini-tts-3-0`, female British English
   preset voice by default) renders the script to MP3.
5. `send_email` — the HTML digest plus the MP3 briefing are sent via the
   Gmail API over HTTPS (raw SMTP is blocked on managed workers).

## Gmail setup (one time)

The workflow sends mail through the Gmail API using OAuth2 (a refresh token
exchanged for short-lived access tokens at send time).

1. In [Google Cloud Console](https://console.cloud.google.com/), create a
   project, **enable the Gmail API**, configure the **OAuth consent screen**
   (External, add your own address as test user) and create an **OAuth client
   ID** of type **Desktop app**.
2. On your machine, run `python3 tools/gmail_setup.py` (see
   `tools/test_gmail_secrets.py` to verify the values) — it prints:
   - Client ID
   - Client secret
   - Refresh token
3. In Mistral Studio → Secrets, create workspace secrets:
   - `gmail_address` — your Gmail address (used as sender and recipient)
   - `gmail_client_id` — the OAuth client ID
   - `gmail_client_secret` — the OAuth client secret
   - `gmail_refresh_token` — the refresh token from the setup script
4. Bind all four secrets to the deployment (the code also accepts lowercase
   env var names, which is what the console uses by default).

## Deploy

```bash
mistral apps deploy
```

This builds the pushed commit on Mistral Cloud and starts the worker as a
managed deployment named `tech-news-digest-worker`. The deployment must bind:

| Workspace secret         | Env var                |
| ------------------------ | ---------------------- |
| `gmail_address`          | `GMAIL_ADDRESS`        |
| `gmail_client_id`        | `GMAIL_CLIENT_ID`      |
| `gmail_client_secret`    | `GMAIL_CLIENT_SECRET`  |
| `gmail_refresh_token`    | `GMAIL_REFRESH_TOKEN`  |

## Run (one-shot)

- In Mistral Studio: Workflows → `tech_news_digest` → Start Workflow
  (optional input: `{"hours_back": 24, "min_items": 10, "max_items": 15}`).
- Or by API:

```bash
curl -X POST https://api.mistral.ai/v1/workflows/tech_news_digest/execute \
  -H "Authorization: Bearer $MISTRAL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"input": {}}'
```

## Input parameters

| Parameter         | Default            | Description                              |
| ----------------- | ------------------ | ---------------------------------------- |
| `hours_back`      | `24`               | How far back to look for news            |
| `min_items`       | `10`               | Minimum stories before widening the net  |
| `max_items`       | `15`               | Maximum stories in the digest            |
| `voice_id`        | `gb_jane_neutral`  | Voxtral TTS preset voice                 |
| `recipient_email` | sender's address   | Override the recipient                   |

## Development

```bash
mistral apps dev --filter worker   # run the worker locally
bunx nx run worker:semgrep         # advisory workflow rules
uvx ruff check apps/worker/src     # lint
```
