
import os
import re
import asyncio
import logging
import threading
from urllib.parse import urlparse, urljoin
from html.parser import HTMLParser

import requests
from flask import Flask, request, abort
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "").strip()

TIMEOUT = 20
MAX_HTML = 1_000_000

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("vplink")

web = Flask(__name__)
app = None
loop = None


@web.get("/")
@web.get("/health")
def health():
    return "VPLINK Resolver Bot online", 200


@web.post("/telegram-webhook")
def telegram_webhook():
    if (
        not WEBHOOK_SECRET
        or request.headers.get("X-Telegram-Bot-Api-Secret-Token")
        != WEBHOOK_SECRET
    ):
        abort(403)

    if app is None or loop is None:
        abort(503)

    try:
        update = Update.de_json(request.get_json(force=True), app.bot)
        asyncio.run_coroutine_threadsafe(
            app.process_update(update), loop
        )
        return "ok", 200
    except Exception:
        log.exception("Webhook update failed")
        return "error", 500


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.refresh = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)

        if tag in ("a", "iframe", "form"):
            key = "action" if tag == "form" else (
                "href" if tag == "a" else "src"
            )
            if a.get(key):
                self.links.append(a[key])

        if (
            tag == "meta"
            and a.get("http-equiv", "").lower() == "refresh"
        ):
            m = re.search(
                r"url\s*=\s*['\"]?([^'\"]+)",
                a.get("content", ""),
                re.I,
            )
            if m:
                self.refresh.append(m.group(1).strip())


def valid(url):
    try:
        p = urlparse(url)
        return p.scheme in ("http", "https") and bool(p.hostname)
    except Exception:
        return False


def is_vplink(url):
    try:
        host = (urlparse(url).hostname or "").lower()
        return host == "vplink.in" or host.endswith(".vplink.in")
    except Exception:
        return False


def resolve(url):
    if not valid(url) or not is_vplink(url):
        return "❌ Please send a valid vplink.in URL."

    try:
        with requests.Session() as s:
            s.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
                )
            })

            r = s.get(
                url,
                timeout=TIMEOUT,
                allow_redirects=True,
                stream=True,
            )

            status = r.status_code
            final = r.url
            history = [x.url for x in r.history]
            html = ""

            if "html" in r.headers.get("Content-Type", "").lower():
                chunks = []
                size = 0

                for chunk in r.iter_content(32768):
                    if not chunk:
                        continue

                    size += len(chunk)
                    if size > MAX_HTML:
                        break

                    chunks.append(chunk)

                html = b"".join(chunks).decode(
                    r.encoding or "utf-8",
                    errors="replace",
                )

            r.close()

        parser = PageParser()
        parser.feed(html)

        candidates = []

        for raw in parser.links + parser.refresh:
            target = urljoin(final, raw.strip())

            if valid(target) and target not in candidates:
                candidates.append(target)

        js_patterns = [
            r'''window\.location\s*=\s*['"]([^'"]+)['"]''',
            r'''location\.href\s*=\s*['"]([^'"]+)['"]''',
            r'''location\.replace\(\s*['"]([^'"]+)['"]\s*\)''',
        ]

        for pattern in js_patterns:
            for raw in re.findall(pattern, html, re.I):
                target = urljoin(final, raw)

                if valid(target) and target not in candidates:
                    candidates.append(target)

        external = [x for x in candidates if not is_vplink(x)]

        lines = [
            "🔎 VPLINK Resolver",
            f"HTTP Status: {status}",
            "",
            "Original URL:",
            url,
            "",
            "Final HTTP URL:",
            final,
            "",
            f"Redirects followed: {len(history)}",
        ]

        if history:
            lines += ["", "Redirect chain:"] + history[:8]

        if external:
            lines += [
                "",
                "Possible external links (check before opening):",
            ] + external[:8]
        else:
            lines += [
                "",
                "⚠️ No external destination found in ordinary "
                "redirects or page source. The site may require "
                "browser interaction or verification.",
            ]

        lines += [
            "",
            "This bot does not bypass CAPTCHA, login, "
            "or anti-bot protections.",
        ]

        return "\n".join(lines)

    except requests.Timeout:
        return "⏳ Request timed out. Please retry."

    except requests.RequestException as e:
        log.warning("Resolver request error: %s", type(e).__name__)
        return "❌ Could not fetch this page: " + type(e).__name__

    except Exception as e:
        log.exception("Resolver failed")
        return "❌ Resolver error: " + type(e).__name__


async def start(update, context):
    await update.effective_message.reply_text(
        "👋 VPLINK Resolver Bot\n\n"
        "Send a vplink.in URL.\n"
        "It follows normal redirects and checks basic page source.\n"
        "/help for details."
    )


async def help_cmd(update, context):
    await update.effective_message.reply_text(
        "Send a vplink.in URL.\n\n"
        "Supports normal HTTP redirects, basic HTML/meta-refresh "
        "and simple JS redirect extraction.\n"
        "CAPTCHA, login and anti-bot checks are not bypassed."
    )


async def handle(update, context):
    msg = update.effective_message

    urls = re.findall(
        r"https?://[^\s<>]+",
        msg.text or "",
        re.I,
    )

    if not urls:
        await msg.reply_text("Please send a vplink.in URL.")
        return

    cleaned = list(dict.fromkeys(
        x.rstrip(".,!?)]}") for x in urls
    ))

    for u in cleaned[:3]:
        if not is_vplink(u):
            await msg.reply_text(
                "❌ Only vplink.in links are supported."
            )
            continue

        pending = await msg.reply_text("⏳ Checking link…")
        result = await asyncio.to_thread(resolve, u)

        try:
            await pending.edit_text(
                result,
                disable_web_page_preview=True,
            )
        except Exception:
            await msg.reply_text(
                result,
                disable_web_page_preview=True,
            )


async def on_error(update, context):
    log.error("Telegram update error: %s", context.error)


def run_web():
    web.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "10000")),
        debug=False,
        use_reloader=False,
        threaded=True,
    )


async def setup_bot():
    global app, loop

    loop = asyncio.get_running_loop()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle)
    )
    app.add_error_handler(on_error)

    await app.initialize()
    await app.start()

    if not PUBLIC_URL.startswith("https://"):
        raise RuntimeError(
            "Set RENDER_EXTERNAL_URL to your Render HTTPS service URL."
        )

    if not WEBHOOK_SECRET:
        raise RuntimeError(
            "Set WEBHOOK_SECRET in Render Environment."
        )

    await app.bot.set_webhook(
        url=PUBLIC_URL + "/telegram-webhook",
        secret_token=WEBHOOK_SECRET,
        drop_pending_updates=False,
    )

    log.info("Telegram webhook active at %s/telegram-webhook", PUBLIC_URL)

    await asyncio.Event().wait()


def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "Set BOT_TOKEN in Render Environment Variables."
        )

    threading.Thread(target=run_web, daemon=True).start()
    asyncio.run(setup_bot())


if __name__ == "__main__":
    main()
