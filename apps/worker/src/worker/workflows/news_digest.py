"""Tech, AI and crypto news digest workflow.

Fetches news from technology and crypto outlets, summarizes the stories with a
Mistral model, renders a short podcast-style audio briefing with Voxtral TTS,
and emails both to the reader's Gmail inbox.

All network I/O and model calls live in activities; the workflow body only
orchestrates.
"""

import asyncio
import base64
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from email.message import EmailMessage
from typing import Literal
from urllib.parse import urlparse

import mistralai.workflows as workflows
from pydantic import BaseModel, Field

TTS_MODEL = "voxtral-mini-tts-3-0"
DIGEST_MODEL = "mistral-medium-latest"
DEFAULT_VOICE = "gb_jane_neutral"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

RSS_FEEDS: list[dict[str, str]] = [
    {"source": "TechCrunch", "url": "https://techcrunch.com/feed/", "category": "Tech"},
    {
        "source": "CoinDesk",
        "url": "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "category": "Crypto",
    },
    {
        "source": "Cointelegraph",
        "url": "https://cointelegraph.com/rss",
        "category": "Crypto",
    },
    {
        "source": "BeInCrypto",
        "url": "https://beincrypto.com/feed/",
        "category": "Crypto",
    },
    {
        "source": "Ars Technica",
        "url": "https://feeds.arstechnica.com/arstechnica/technology-lab",
        "category": "Tech",
    },
    {
        "source": "The Verge",
        "url": "https://www.theverge.com/rss/index.xml",
        "category": "Tech",
    },
    {"source": "Wired", "url": "https://www.wired.com/feed/rss", "category": "Tech"},
]

GOOGLE_NEWS_REUTERS = (
    "https://news.google.com/rss/search"
    "?q=when:2d+allinurl:reuters.com+(technology+OR+AI+OR+crypto)"
    "&hl=en-US&gl=US&ceid=US:en"
)

HN_ALGOLIA_FRONT_PAGE = (
    "https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=50"
)

TECH_KEYWORDS = re.compile(
    r"\b(ai|a\.i\.|artificial intelligence|llm|llms|gpt|chatgpt|openai|anthropic|claude|"
    r"gemini|copilot|mistral|deepseek|machine learning|neural|foundation model|"
    r"chip|chips|semiconductor|gpu|tpu|nvidia|amd|intel|tsmc|"
    r"crypto|cryptocurrency|bitcoin|ethereum|btc|eth|solana|stablecoin|blockchain|"
    r"token|defi|web3|mining|binance|coinbase|sec|regulation|"
    r"startup|startups|funding|venture|ipo|acquisition|acquires|merger|layoffs|"
    r"saas|cloud|aws|azure|google cloud|api|developer|developers|programming|"
    r"open source|software|hardware|app|apps|platform|browser|"
    r"security|breach|hacked|cyber|ransomware|malware|privacy|data|"
    r"robot|robotics|humanoid|quantum|battery|ev|electric vehicle|self-driving|"
    r"autonomous|spacex|tesla|apple|google|microsoft|meta|amazon|netflix|"
    r"social media|antitrust|smartphone|laptop|internet|5g|6g|fiber)\b",
    re.IGNORECASE,
)

EXCLUDE_PATTERNS = re.compile(
    r"^(ask hn|tell hn|polls?:|who is hiring|who wants to be hired|freelancer)",
    re.IGNORECASE,
)

PERSONAL_BLOG_HOSTS = {
    "medium.com",
    "substack.com",
    "dev.to",
    "hashnode.com",
    "wordpress.com",
    "blogspot.com",
    "ghost.io",
    "notion.site",
}


class NewsItem(BaseModel):
    title: str
    url: str
    source: str
    summary: str = ""
    category: Literal["AI", "Crypto", "Tech"]


class DigestSection(BaseModel):
    headline: str
    summary: str
    why_it_matters: str
    url: str
    source: str
    category: Literal["AI", "Crypto", "Tech"]


class DigestContent(BaseModel):
    sections: list[DigestSection]


class DigestParams(BaseModel):
    hours_back: int = Field(default=24, ge=1, le=168)
    min_items: int = Field(default=10, ge=3, le=30)
    max_items: int = Field(default=15, ge=3, le=30)
    voice_id: str = DEFAULT_VOICE
    recipient_email: str | None = Field(
        default=None,
        description="Override recipient; defaults to the GMAIL_ADDRESS secret.",
    )


class DigestResult(BaseModel):
    subject: str
    stories: int
    emailed_to: str
    audio_bytes: int
    sources_used: list[str]


@workflows.activity(start_to_close_timeout=timedelta(minutes=3))
async def fetch_news(hours_back: int, min_items: int) -> list[NewsItem]:
    """Pull tech and crypto stories from RSS feeds, Google News (Reuters) and Hacker News."""
    import time

    import httpx

    cutoff = time.time() - hours_back * 3600
    items: dict[str, NewsItem] = {}

    async def add(
        title: str,
        url: str,
        source: str,
        summary: str,
        published: float,
        forced_cat: str | None,
    ) -> None:
        title = (title or "").strip().replace("\n", " ")
        url = (url or "").strip()
        if not title or not url or url in items or published < cutoff:
            return
        if EXCLUDE_PATTERNS.search(title):
            return
        host = urlparse(url).netloc.removeprefix("www.")
        if host in PERSONAL_BLOG_HOSTS:
            return
        if forced_cat is None:
            blob = f"{title} {summary}"
            if not TECH_KEYWORDS.search(blob):
                return
        cat = forced_cat or (
            "AI"
            if re.search(r"\b(ai|llm|gpt|openai|anthropic|model)\b", blob, re.IGNORECASE)
            else "Tech"
        )
        items[url] = NewsItem(
            title=title,
            url=url,
            source=source,
            summary=summary.strip()[:500],
            category=cat,
        )

    def parse_rss(xml_text: bytes) -> list[tuple[str, str, str, float]]:
        out: list[tuple[str, str, str, float]] = []
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return out
        for item in root.iter():
            if item.tag.rsplit("}", 1)[-1] != "item":
                continue
            title = link = summary = ""
            published = 0.0
            for child in item:
                tag = child.tag.rsplit("}", 1)[-1]
                if tag == "title":
                    title = child.text or ""
                elif tag == "link":
                    link = (child.text or "").strip()
                elif tag in ("description", "summary"):
                    summary = re.sub(r"<[^>]+>", " ", child.text or "")
                elif tag in ("pubDate", "published", "updated"):
                    from email.utils import parsedate_to_datetime

                    try:
                        published = parsedate_to_datetime(child.text).timestamp()
                    except (TypeError, ValueError):
                        published = 0.0
            out.append((title, link, summary, published))
        return out

    async def fetch_url(client: httpx.AsyncClient, url: str) -> bytes | None:
        try:
            resp = await client.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=15,
                follow_redirects=True,
            )
            resp.raise_for_status()
            return resp.content
        except httpx.HTTPError:
            return None

    async with httpx.AsyncClient() as client:
        feed_results = await asyncio.gather(
            *(fetch_url(client, f["url"]) for f in RSS_FEEDS)
        )
        for feed, content in zip(RSS_FEEDS, feed_results):
            if content is None:
                continue
            for title, link, summary, published in parse_rss(content):
                await add(
                    title, link, feed["source"], summary, published, feed["category"]
                )

        reuters = await fetch_url(client, GOOGLE_NEWS_REUTERS)
        if reuters is not None:
            for title, link, summary, published in parse_rss(reuters):
                title = re.sub(r"\s*-\s*Reuters\s*$", "", title)
                await add(title, link, "Reuters", summary, published, None)

        hn_resp = await fetch_url(client, HN_ALGOLIA_FRONT_PAGE)
        if hn_resp is not None:
            try:
                hits = json.loads(hn_resp).get("hits", [])
            except (json.JSONDecodeError, AttributeError):
                hits = []
            hits = sorted(hits, key=lambda h: h.get("points") or 0, reverse=True)
            for hit in hits[:40]:
                url = (
                    hit.get("url")
                    or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
                )
                await add(
                    hit.get("title") or "",
                    url,
                    "Hacker News",
                    hit.get("story_text") or "",
                    hit.get("created_at_i") or 0.0,
                    None,
                )

    ranked = sorted(
        items.values(), key=lambda i: (i.category != "AI", i.category != "Crypto")
    )
    if len(ranked) < min_items:
        ranked = sorted(items.values(), key=lambda i: i.title)
    return ranked


@workflows.activity(start_to_close_timeout=timedelta(minutes=4))
async def summarize_news(items: list[NewsItem], max_items: int) -> DigestContent:
    """Rank and summarize the stories into a structured digest."""
    from mistralai.workflows.plugins.mistralai import (
        ChatCompletionRequest,
        UserMessage,
        chat_parse_to_model,
    )

    shortlist = items[:max_items]
    lines = "\n".join(
        f"- [{i.category}] {i.title} ({i.source}) {i.url}\n  {i.summary}"
        for i in shortlist
    )
    request = ChatCompletionRequest(
        model=DIGEST_MODEL,
        messages=[
            UserMessage(
                content=(
                    "You are the editor of a daily technology newsletter for a busy tech professional. "
                    "From the candidate stories below, select the most newsworthy items for the tech industry, "
                    "AI and crypto. Drop stories that are personal blogs, gossip, sports, entertainment, "
                    "or anything not relevant to the technology industry. "
                    "Never invent facts: summaries must be grounded in the given title and summary text.\n\n"
                    "For each selected story return: headline (punchy, max 15 words), summary (2 sentences), "
                    "why_it_matters (1 sentence), url, source, and category (AI, Crypto or Tech).\n\n"
                    f"Candidate stories:\n{lines}"
                )
            )
        ],
    )
    return await chat_parse_to_model(DigestContent, request)


@workflows.activity(start_to_close_timeout=timedelta(minutes=4))
async def write_podcast_script(digest: DigestContent) -> str:
    """Write a 1-2 minute podcast-style script presenting the headlines."""
    from mistralai.workflows.plugins.mistralai import (
        ChatCompletionRequest,
        UserMessage,
        mistralai_chat_complete,
    )

    lines = "\n".join(f"- {s.headline}: {s.summary}" for s in digest.sections)
    request = ChatCompletionRequest(
        model=DIGEST_MODEL,
        messages=[
            UserMessage(
                content=(
                    "Write a podcast-style script for a single female news presenter covering today's "
                    "tech, AI and crypto headlines. Requirements: warm, energetic news-anchor tone; "
                    "one short intro sentence with today's date placeholder-free phrasing; then present "
                    "each headline with one crisp sentence; end with a one-sentence sign-off. "
                    "Plain speech only: no markdown, no stage directions, no sound-effect notes, "
                    "no URLs, no emoji. Target 240-280 words so it reads in about 90 seconds.\n\n"
                    f"Headlines:\n{lines}"
                )
            )
        ],
    )
    result = await mistralai_chat_complete(request)
    return result.choices[0].message.content or ""


@workflows.activity(start_to_close_timeout=timedelta(minutes=5))
async def render_audio(script: str, voice_id: str) -> str:
    """Render the script to MP3 with Voxtral TTS; returns base64-encoded audio."""
    from mistralai.workflows.plugins.mistralai import get_mistral_client

    client = get_mistral_client()
    response = await client.audio.speech.complete_async(
        model=TTS_MODEL,
        input=script,
        voice_id=voice_id,
        response_format="mp3",
    )
    return base64.b64encode(base64.b64decode(response.audio_data)).decode()


def _env(*names: str) -> str:
    """Return the first non-empty env var among *names* (handles casing of secret bindings)."""
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return ""


@workflows.activity(
    start_to_close_timeout=timedelta(minutes=3), retry_policy_max_attempts=2
)
async def send_email(
    subject: str, html: str, audio_b64: str, recipient: str | None
) -> str:
    """Send the digest to Gmail via the Gmail API, with the MP3 briefing attached."""
    import httpx

    sender = _env("GMAIL_ADDRESS", "gmail_address")
    client_id = _env("GMAIL_CLIENT_ID", "gmail_client_id")
    client_secret = _env(
        "GMAIL_CLIENT_SECRET",
        "gmail_client_secret",
        "gmail_client_secret_2",
        "gmail_client_secret_3",
    )
    refresh_token = _env(
        "GMAIL_REFRESH_TOKEN", "gmail_refresh_token", "gmail_refresh_token_2"
    )
    to = recipient or sender
    if not sender or not to:
        raise workflows.WorkflowError(
            "Gmail is not configured: bind the workspace secret gmail_address "
            "to this deployment."
        )
    if not (client_id and client_secret and refresh_token):
        raise workflows.WorkflowError(
            "Gmail API is not configured: bind the workspace secrets "
            "gmail_client_id, gmail_client_secret and gmail_refresh_token "
            "to this deployment (tools/gmail_setup.py obtains the refresh token)."
        )

    message = EmailMessage()
    message["From"] = f"Tech Digest <{sender}>"
    message["To"] = to
    message["Subject"] = subject
    message.set_content("Open this email in an HTML-capable client to read the digest.")
    message.add_alternative(html, subtype="html")
    message.add_attachment(
        base64.b64decode(audio_b64),
        maintype="audio",
        subtype="mpeg",
        filename="tech-digest-briefing.mp3",
    )
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()

    async with httpx.AsyncClient(timeout=30) as client:
        token_response = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if token_response.status_code != 200:
            raise workflows.WorkflowError(
                f"Gmail token refresh failed ({token_response.status_code}): {token_response.text[:300]}"
            )
        access_token = token_response.json()["access_token"]

        send_response = await client.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"raw": raw},
            timeout=60,
        )
    if send_response.status_code != 200:
        raise workflows.WorkflowError(
            f"Gmail send failed ({send_response.status_code}): {send_response.text[:300]}"
        )
    return to


def _digest_html(digest: DigestContent, subject_date: str) -> str:
    sections = {
        "AI": [s for s in digest.sections if s.category == "AI"],
        "Crypto": [s for s in digest.sections if s.category == "Crypto"],
        "Tech": [s for s in digest.sections if s.category == "Tech"],
    }
    emoji = {"AI": "🤖", "Crypto": "🪙", "Tech": "💻"}
    parts = [
        f"<h2>Tech, AI & Crypto Digest — {subject_date}</h2>",
        "<p>Your one-minute audio briefing is attached (<code>tech-digest-briefing.mp3</code>).</p>",
    ]
    for name, items in sections.items():
        if not items:
            continue
        parts.append(f"<h3>{emoji[name]} {name}</h3>")
        for s in items:
            parts.append(
                f'<p><b><a href="{s.url}">{s.headline}</a></b> '
                f"<i>({s.source})</i><br>{s.summary}<br>"
                f"<small><b>Why it matters:</b> {s.why_it_matters}</small></p>"
            )
    parts.append(
        "<p><small>Sources: Hacker News, TechCrunch, Reuters, CoinDesk, Cointelegraph, "
        "BeInCrypto, Ars Technica, The Verge, Wired.</small></p>"
    )
    return "\n".join(parts)


@workflows.workflow.define(
    name="tech_news_digest", execution_timeout=timedelta(minutes=15)
)
class TechNewsDigestWorkflow:
    """Fetch, summarize, narrate and email the latest tech, AI and crypto news."""

    @workflows.workflow.entrypoint
    async def run(self, params: DigestParams) -> DigestResult:
        items = await fetch_news(params.hours_back, params.min_items)
        if not items:
            raise workflows.WorkflowError(
                "No relevant news found in the requested window."
            )

        digest = await summarize_news(items, params.max_items)
        script = await write_podcast_script(digest)
        audio_b64 = await render_audio(script, params.voice_id)

        today = workflows.workflow.now().strftime("%a %d %b %Y")
        subject = f"Tech & AI Digest — {today}"
        html = _digest_html(digest, today)
        to = await send_email(subject, html, audio_b64, params.recipient_email)

        return DigestResult(
            subject=subject,
            stories=len(digest.sections),
            emailed_to=to,
            audio_bytes=len(base64.b64decode(audio_b64)),
            sources_used=sorted({s.source for s in digest.sections}),
        )
