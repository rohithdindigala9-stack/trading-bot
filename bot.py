import os
import logging
import json
from datetime import datetime, time, timedelta
import pytz
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes, MessageHandler, filters
)

# ── Config ──────────────────────────────────────────────────────────────────
TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
CHAT_ID = os.environ.get("CHAT_ID", "")          # auto-captured on /start
DATA_FILE = "news_events.json"
TZ = pytz.timezone("America/New_York")            # change if needed

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ── Persistent storage helpers ───────────────────────────────────────────────
def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE) as f:
            return json.load(f)
    return {"events": [], "chat_id": "", "alerts_on": True}

def save_data(data):
    with open(DATA_FILE, "w") as f:
        json.dump(data, f, indent=2)

# ── Trading rules ─────────────────────────────────────────────────────────────
RULES = [
    "🚫 NO trades 30 minutes BEFORE any high-impact news",
    "🚫 NO trades 30 minutes AFTER any high-impact news",
    "📊 NFP week: use ONLY the same key levels from NFP Friday — no new levels",
    "🚫 FOMC day: NO trades during the SECOND SESSION (after announcement)",
    "⏰ Always check the economic calendar BEFORE the session starts",
    "🧘 If you missed the setup due to news — let it go. Next one will come.",
    "🔁 High-impact news = NFP, FOMC, CPI, PPI, GDP, Unemployment Claims",
]

# ── Scheduled alert helpers ───────────────────────────────────────────────────
async def send_alert(context: ContextTypes.DEFAULT_TYPE, message: str):
    data = load_data()
    cid = context.job.chat_id if hasattr(context.job, "chat_id") else data.get("chat_id")
    if cid:
        await context.bot.send_message(chat_id=cid, text=message, parse_mode="Markdown")

# Daily morning briefing  ── 08:00 NY time
async def morning_briefing(context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    if not data.get("alerts_on", True):
        return

    today = datetime.now(TZ).strftime("%Y-%m-%d")
    today_events = [e for e in data.get("events", []) if e["date"] == today]

    msg = "☀️ *GOOD MORNING — TRADING DAY BRIEFING*\n\n"
    msg += "📋 *Your Core Rules (read before trading):*\n"
    for r in RULES:
        msg += f"  {r}\n"

    if today_events:
        msg += "\n⚠️ *HIGH-IMPACT NEWS TODAY:*\n"
        for ev in today_events:
            msg += f"  🔴 *{ev['name']}* at `{ev['time']}` ET\n"
        msg += "\n❗ Plan your sessions around these times!"
    else:
        msg += "\n✅ *No high-impact events logged for today.*\n"
        msg += "  (Always double-check your calendar anyway)"

    await send_alert(context, msg)

# Pre-news warning ── runs every minute, checks upcoming events
async def pre_news_check(context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    if not data.get("alerts_on", True):
        return

    now = datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    today_events = [e for e in data.get("events", []) if e["date"] == today]

    for ev in today_events:
        try:
            ev_time = TZ.localize(datetime.strptime(f"{today} {ev['time']}", "%Y-%m-%d %H:%M"))
        except Exception:
            continue

        diff_minutes = (ev_time - now).total_seconds() / 60

        # 30-min warning
        if 29 <= diff_minutes <= 31 and not ev.get("warned_30"):
            ev["warned_30"] = True
            save_data(data)
            msg = (
                f"⚠️⚠️ *30-MIN NEWS WARNING* ⚠️⚠️\n\n"
                f"🔴 *{ev['name']}* in ~30 minutes (`{ev['time']}` ET)\n\n"
                f"🚫 *DO NOT OPEN NEW TRADES NOW*\n"
                f"📌 Close or secure any open positions.\n"
                f"⏳ Stay out until 30 mins AFTER the release."
            )
            await send_alert(context, msg)

        # 5-min final warning
        if 4 <= diff_minutes <= 6 and not ev.get("warned_5"):
            ev["warned_5"] = True
            save_data(data)
            msg = (
                f"🚨🚨 *5-MIN FINAL WARNING* 🚨🚨\n\n"
                f"🔴 *{ev['name']}* in 5 minutes!\n\n"
                f"🛑 *HANDS OFF THE KEYBOARD!*\n"
                f"No entries. Secure your trades NOW."
            )
            await send_alert(context, msg)

        # Post-news all-clear
        if -31 <= diff_minutes <= -29 and not ev.get("warned_post"):
            ev["warned_post"] = True
            save_data(data)
            msg = (
                f"✅ *ALL CLEAR — 30 MINS AFTER {ev['name']}*\n\n"
                f"The volatility window has passed.\n"
                f"📊 You may resume trading if your setup is valid.\n"
                f"⚠️ Remember: NFP week → use same levels only!"
            )
            await send_alert(context, msg)

    save_data(data)

# FOMC second-session block reminder
async def fomc_second_session_warning(context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    if not data.get("alerts_on", True):
        return

    today = datetime.now(TZ).strftime("%Y-%m-%d")
    fomc_events = [e for e in data.get("events", []) if e["date"] == today and "FOMC" in e["name"].upper()]

    if fomc_events:
        msg = (
            "🏛️ *FOMC DAY — SECOND SESSION REMINDER*\n\n"
            "🚫 *DO NOT TRADE in the second session today.*\n"
            "The FOMC announcement creates extreme unpredictability.\n\n"
            "📌 Rule: FOMC day = first session only (if at all)\n"
            "🧘 Sit on your hands. Protect your account."
        )
        await send_alert(context, msg)

# NFP next-week reminder (runs every Monday)
async def nfp_week_reminder(context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    if not data.get("alerts_on", True):
        return

    # Check if last Friday had NFP
    now = datetime.now(TZ)
    last_friday = now - timedelta(days=now.weekday() + 3)
    last_fri_str = last_friday.strftime("%Y-%m-%d")
    nfp_last_fri = [e for e in data.get("events", []) if e["date"] == last_fri_str and "NFP" in e["name"].upper()]

    if nfp_last_fri:
        msg = (
            "📅 *NFP WEEK REMINDER — MONDAY*\n\n"
            "NFP was released last Friday.\n\n"
            "📊 *This week's rule:*\n"
            "✅ Use ONLY the same key levels from last Friday's NFP session.\n"
            "🚫 Do NOT create new levels this week.\n"
            "🔁 Stick to the structure NFP gave you."
        )
        await send_alert(context, msg)

# ── /start ────────────────────────────────────────────────────────────────────
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    data["chat_id"] = str(update.effective_chat.id)
    save_data(data)

    # Schedule jobs (only if not already running)
    jobs = context.job_queue

    # Morning briefing 08:00 ET daily
    jobs.run_daily(morning_briefing, time=time(8, 0, tzinfo=TZ),
                   name="morning_briefing", chat_id=update.effective_chat.id)

    # Pre-news check every minute
    jobs.run_repeating(pre_news_check, interval=60, first=10,
                       name="pre_news_check", chat_id=update.effective_chat.id)

    # FOMC second-session warning 13:30 ET daily
    jobs.run_daily(fomc_second_session_warning, time=time(13, 30, tzinfo=TZ),
                   name="fomc_warning", chat_id=update.effective_chat.id)

    # NFP week reminder every Monday 07:45 ET
    jobs.run_daily(nfp_week_reminder, time=time(7, 45, tzinfo=TZ),
                   days=(0,), name="nfp_reminder", chat_id=update.effective_chat.id)

    await update.message.reply_text(
        "✅ *Trading Alert Bot is LIVE!*\n\n"
        "You'll receive:\n"
        "  📋 Daily 8am briefing with today's events\n"
        "  ⚠️ 30-min & 5-min pre-news warnings\n"
        "  ✅ Post-news all-clear alerts\n"
        "  🏛️ FOMC session block reminders\n"
        "  📊 NFP week level reminders\n\n"
        "Commands:\n"
        "  /addevent — Add news event\n"
        "  /listevents — Show upcoming events\n"
        "  /removeevent — Remove an event\n"
        "  /rules — Show all trading rules\n"
        "  /status — Bot status\n"
        "  /togglealerts — Pause/resume alerts",
        parse_mode="Markdown"
    )

# ── /rules ────────────────────────────────────────────────────────────────────
async def show_rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = "📋 *YOUR TRADING RULES*\n\n"
    for i, r in enumerate(RULES, 1):
        msg += f"{i}. {r}\n"
    msg += "\n🧠 *Read these every morning before the session.*"
    await update.message.reply_text(msg, parse_mode="Markdown")

# ── /addevent ─────────────────────────────────────────────────────────────────
async def add_event(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Usage: /addevent YYYY-MM-DD HH:MM Event Name"""
    args = context.args
    if len(args) < 3:
        await update.message.reply_text(
            "Usage: `/addevent YYYY-MM-DD HH:MM Event Name`\n"
            "Example: `/addevent 2025-07-05 08:30 NFP`\n"
            "Example: `/addevent 2025-07-30 14:00 FOMC Statement`",
            parse_mode="Markdown"
        )
        return

    date_str = args[0]
    time_str = args[1]
    event_name = " ".join(args[2:])

    # Validate date
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        await update.message.reply_text("❌ Invalid date. Use YYYY-MM-DD format.")
        return

    try:
        datetime.strptime(time_str, "%H:%M")
    except ValueError:
        await update.message.reply_text("❌ Invalid time. Use HH:MM (24h) format.")
        return

    data = load_data()
    data["events"].append({
        "date": date_str,
        "time": time_str,
        "name": event_name,
        "warned_30": False,
        "warned_5": False,
        "warned_post": False
    })
    save_data(data)

    await update.message.reply_text(
        f"✅ Event added!\n\n"
        f"📅 Date: `{date_str}`\n"
        f"⏰ Time: `{time_str}` ET\n"
        f"📌 Name: *{event_name}*\n\n"
        f"You'll get warnings 30 mins & 5 mins before.",
        parse_mode="Markdown"
    )

# ── /listevents ───────────────────────────────────────────────────────────────
async def list_events(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    events = sorted(data.get("events", []), key=lambda e: (e["date"], e["time"]))

    today = datetime.now(TZ).strftime("%Y-%m-%d")
    upcoming = [e for e in events if e["date"] >= today]

    if not upcoming:
        await update.message.reply_text("📭 No upcoming events. Add with /addevent")
        return

    msg = "📅 *UPCOMING NEWS EVENTS*\n\n"
    for i, e in enumerate(upcoming, 1):
        msg += f"`{i}.` 🔴 *{e['name']}*\n"
        msg += f"     📅 {e['date']} at `{e['time']}` ET\n\n"

    msg += "Remove with: /removeevent [number]"
    await update.message.reply_text(msg, parse_mode="Markdown")

# ── /removeevent ──────────────────────────────────────────────────────────────
async def remove_event(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    upcoming = sorted(
        [(i, e) for i, e in enumerate(data["events"]) if e["date"] >= today],
        key=lambda x: (x[1]["date"], x[1]["time"])
    )

    if not context.args:
        await update.message.reply_text(
            "Usage: `/removeevent 2` (use the number from /listevents)",
            parse_mode="Markdown"
        )
        return

    try:
        idx = int(context.args[0]) - 1
        orig_idx, ev = upcoming[idx]
        data["events"].pop(orig_idx)
        save_data(data)
        await update.message.reply_text(f"✅ Removed: *{ev['name']}* on {ev['date']}", parse_mode="Markdown")
    except (ValueError, IndexError):
        await update.message.reply_text("❌ Invalid number. Check /listevents first.")

# ── /togglealerts ─────────────────────────────────────────────────────────────
async def toggle_alerts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    data["alerts_on"] = not data.get("alerts_on", True)
    save_data(data)
    status = "✅ ON" if data["alerts_on"] else "⏸️ PAUSED"
    await update.message.reply_text(f"Alerts are now: *{status}*", parse_mode="Markdown")

# ── /status ───────────────────────────────────────────────────────────────────
async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    today_events = [e for e in data.get("events", []) if e["date"] == today]
    alerts = "✅ ON" if data.get("alerts_on", True) else "⏸️ PAUSED"
    now_et = datetime.now(TZ).strftime("%H:%M")

    msg = (
        f"🤖 *BOT STATUS*\n\n"
        f"🕐 Current time (ET): `{now_et}`\n"
        f"🔔 Alerts: {alerts}\n"
        f"📅 Events today: *{len(today_events)}*\n"
    )
    if today_events:
        for e in today_events:
            msg += f"  🔴 {e['name']} @ {e['time']} ET\n"

    await update.message.reply_text(msg, parse_mode="Markdown")

# ── /testwarning (for testing) ────────────────────────────────────────────────
async def test_warning(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "⚠️⚠️ *TEST — 30-MIN NEWS WARNING* ⚠️⚠️\n\n"
        "🔴 *NFP* in ~30 minutes\n\n"
        "🚫 *DO NOT OPEN NEW TRADES NOW*\n"
        "📌 Close or secure any open positions.\n"
        "⏳ Stay out until 30 mins AFTER the release.\n\n"
        "_(This was a test alert)_",
        parse_mode="Markdown"
    )

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("rules", show_rules))
    app.add_handler(CommandHandler("addevent", add_event))
    app.add_handler(CommandHandler("listevents", list_events))
    app.add_handler(CommandHandler("removeevent", remove_event))
    app.add_handler(CommandHandler("togglealerts", toggle_alerts))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("testwarning", test_warning))

    logger.info("Bot started...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
