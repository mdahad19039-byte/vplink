import os, re, asyncio, logging, threading
from urllib.parse import urlparse, urljoin
from html.parser import HTMLParser
import requests
from flask import Flask
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

# Render Dashboard > Environment: BOT_TOKEN
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
TIMEOUT = 25
MAX_HTML = 2_000_000
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("vplink")
web = Flask(__name__)

@web.get("/")
@web.get("/health")
def health():
    return "VPLINK Telegram bot is running", 200

class Parser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.refresh = [], []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"): self.links.append(a["href"])
        if tag == "iframe" and a.get("src"): self.links.append(a["src"])
        if tag == "meta" and a.get("http-equiv", "").lower() == "refresh":
            m = re.search(r"url\s*=\s*[\'\"]?([^\'\"]+)", a.get("content", ""), re.I)
            if m: self.refresh.append(m.group(1).strip())

def valid(url):
    try:
        p=urlparse(url)
        return p.scheme in ("http","https") and bool(p.hostname)
    except Exception: return False

def vplink(url):
    try:
        h=(urlparse(url).hostname or "").lower()
        return h=="vplink.in" or h.endswith(".vplink.in")
    except Exception: return False

def resolve(url):
    if not valid(url) or not vplink(url): return "❌ Send a valid vplink.in URL."
    try:
        with requests.Session() as s:
            s.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"})
            r=s.get(url,timeout=TIMEOUT,allow_redirects=True,stream=True)
            status, final, history=r.status_code,r.url,[x.url for x in r.history]
            chunks=[]; size=0
            if "html" in r.headers.get("Content-Type","").lower():
                for chunk in r.iter_content(65536):
                    if not chunk: continue
                    size+=len(chunk)
                    if size>MAX_HTML: break
                    chunks.append(chunk)
            html=b"".join(chunks).decode(r.encoding or "utf-8",errors="replace")
            r.close()
            p=Parser(); p.feed(html)
            links=[]
            for raw in p.links+p.refresh:
                u=urljoin(final,raw)
                if valid(u) and u not in links: links.append(u)
            patterns=[r"""window\.location\s*=\s*[\'\"]([^\'\"]+)[\'\"]""",
                      r"""location\.href\s*=\s*[\'\"]([^\'\"]+)[\'\"]""",
                      r"""location\.replace\(\s*[\'\"]([^\'\"]+)[\'\"]\s*\)"""]
            for pat in patterns:
                for m in re.findall(pat,html,re.I):
                    u=urljoin(final,m)
                    if valid(u) and u not in links: links.append(u)
            outside=[u for u in links if (urlparse(u).hostname or "").lower() not in ("vplink.in",) and not (urlparse(u).hostname or "").lower().endswith(".vplink.in")]
            out=["🔎 VPLINK Resolver",f"HTTP Status: {status}","","Original:",url,"","Final HTTP URL:",final,"",f"Redirects followed: {len(history)}"]
            if history: out+=["","Redirect history:"]+history[:8]
            if outside: out+=["","Possible external page links (not guaranteed download links):"]+outside[:8]
            else: out+=["","⚠️ No direct external destination found in ordinary redirects/HTML. The page may require client-side interaction or verification."]
            out+=["","This bot does not defeat CAPTCHA, login checks, or anti-bot protections."]
            return "\n".join(out)
    except requests.exceptions.Timeout: return "⏳ Link timed out. Try again later."
    except requests.exceptions.RequestException as e:
        log.exception("Request failed"); return "❌ Request failed: "+type(e).__name__
    except Exception as e:
        log.exception("Resolver error"); return "❌ Resolver error: "+type(e).__name__

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("👋 VPLINK Resolver Bot\n\nSend a vplink.in URL. I follow ordinary HTTP redirects and inspect basic HTML links.\n\n/help for help.")

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Send /start, then a vplink.in URL. CAPTCHA, login, and anti-bot checks are not bypassed.")

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    urls=re.findall(r"https?://[^\s<>]+",update.message.text or "",re.I)
    if not urls:
        await update.message.reply_text("Send a vplink.in URL."); return
    for u in list(dict.fromkeys(x.rstrip(".,!?)]}") for x in urls))[:3]:
        if not vplink(u):
            await update.message.reply_text("❌ Only vplink.in URLs are supported."); continue
        m=await update.message.reply_text("⏳ Checking link...")
        result=await asyncio.to_thread(resolve,u)
        try: await m.edit_text(result,disable_web_page_preview=True)
        except Exception: await update.message.reply_text(result,disable_web_page_preview=True)

async def errors(update, context):
    log.error("Telegram error: %s",context.error)

def serve():
    web.run(host="0.0.0.0",port=int(os.environ.get("PORT","10000")),use_reloader=False)

def main():
    if not BOT_TOKEN: raise RuntimeError("Set BOT_TOKEN in Render Environment Variables.")
    app=Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start",start))
    app.add_handler(CommandHandler("help",help_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,handle))
    app.add_error_handler(errors)
    threading.Thread(target=serve,daemon=True).start()
    log.info("Telegram polling started")
    app.run_polling(drop_pending_updates=False)

if __name__=="__main__": main()
