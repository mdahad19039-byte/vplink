# VPLINK Resolver Telegram Bot — Render Web Service

1. Upload these files to a GitHub repository.
2. Render → New → Web Service → connect repo.
3. Build command: `pip install -r requirements.txt`
4. Start command: `python app.py`
5. Render Environment → add `BOT_TOKEN` and paste your Telegram bot token.
6. Deploy. Visit your Render URL or `/health` to confirm service is alive.
7. Telegram: send `/start`, then a vplink.in URL.

This runs Telegram long polling alongside a Flask health endpoint for Render's web service port. Keep only one live instance per bot token to avoid polling conflicts. Free Render services may sleep; paid service is more reliable for continuous bots.

Resolver follows ordinary HTTP redirects and parses basic HTML, meta refresh, and simple JS redirect patterns. It does not guarantee extraction of site-specific final links and does not bypass CAPTCHA, login, or anti-bot protections. Keep BOT_TOKEN private; revoke it with BotFather if exposed.
