"""
WhatsApp Ground Booking Bot
Uses Twilio for WhatsApp + Flask webhook
"""

import json
import os
from datetime import date, timedelta
from flask import Flask, request
from twilio.twiml.messaging_response import MessagingResponse

app = Flask(__name__)

# ─── Config ────────────────────────────────────────────────────────────────────
DATA_FILE = os.path.join(os.path.dirname(__file__), "../data/bookings.json")

MATCHES = [
    {"id": "m1", "time": "7:00 AM",  "label": "Morning Match"},
    {"id": "m2", "time": "11:00 AM", "label": "Midday Match"},
    {"id": "m3", "time": "2:00 PM",  "label": "Afternoon Match"},
]
MAX_SLOTS = 2

# ─── Date helpers ───────────────────────────────────────────────────────────────
def get_current_sunday() -> str:
    """Return the most recent Sunday (or today if Sunday) as YYYY-MM-DD."""
    today = date.today()
    days_since_sunday = today.weekday() + 1  # Mon=1 … Sun=0→7
    days_since_sunday = days_since_sunday % 7
    sunday = today - timedelta(days=days_since_sunday)
    return sunday.isoformat()

def format_sunday_display(iso: str) -> str:
    d = date.fromisoformat(iso)
    return d.strftime("%-d %B %Y")  # e.g. "20 April 2025"

# ─── Booking store ──────────────────────────────────────────────────────────────
def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {"week": None, "bookings": {}, "sessions": {}}
    with open(DATA_FILE) as f:
        return json.load(f)

def save_data(data: dict):
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w") as f:
        json.dump(data, f, indent=2)

def get_store() -> dict:
    """Return a fresh, week-rolled store."""
    data = load_data()
    current_week = get_current_sunday()
    if data.get("week") != current_week:
        # New week — reset bookings, keep sessions
        data = {"week": current_week, "bookings": {m["id"]: [] for m in MATCHES}, "sessions": {}}
        save_data(data)
    return data

def get_match_bookings(data: dict, match_id: str) -> list:
    return data["bookings"].get(match_id, [])

def slots_available(data: dict, match_id: str) -> int:
    return MAX_SLOTS - len(get_match_bookings(data, match_id))

def already_booked(data: dict, match_id: str, phone: str) -> bool:
    return any(b["phone"] == phone for b in get_match_bookings(data, match_id))

def add_booking(data: dict, match_id: str, phone: str, name: str):
    data["bookings"][match_id].append({"phone": phone, "name": name})
    save_data(data)

# ─── Session helpers ────────────────────────────────────────────────────────────
# Session tracks a user mid-conversation (awaiting name after picking a match)
def get_session(data: dict, phone: str) -> dict:
    return data["sessions"].get(phone, {})

def set_session(data: dict, phone: str, session: dict):
    data["sessions"][phone] = session
    save_data(data)

def clear_session(data: dict, phone: str):
    data["sessions"].pop(phone, None)
    save_data(data)

# ─── Message builders ───────────────────────────────────────────────────────────
def build_menu(data: dict) -> str:
    sunday = format_sunday_display(data["week"])
    lines = [f"⚽ *Sunday Ground Bookings*", f"📅 {sunday}", ""]
    for i, m in enumerate(MATCHES, 1):
        avail = slots_available(data, m["id"])
        booked_names = [b["name"] for b in get_match_bookings(data, m["id"])]
        if avail == 0:
            status = "🔴 FULL"
        elif avail == 1:
            status = "🟡 1 slot left"
        else:
            status = "🟢 2 slots open"
        lines.append(f"*{i}. {m['time']}* – {m['label']}")
        lines.append(f"   {status}")
        if booked_names:
            lines.append(f"   Players: {', '.join(booked_names)}")
        lines.append("")
    lines.append("Reply with *1*, *2*, or *3* to book a slot.")
    lines.append("Reply *menu* anytime to see this list.")
    return "\n".join(lines)

def build_confirm(match: dict, sunday: str) -> str:
    return (
        f"🏟️ You're booking a slot for:\n"
        f"*{match['time']}* – {match['label']}\n"
        f"📅 {format_sunday_display(sunday)}\n\n"
        f"Please reply with your *full name* to confirm."
    )

# ─── Webhook ────────────────────────────────────────────────────────────────────
@app.route("/webhook", methods=["POST"])
def webhook():
    incoming = request.form.get("Body", "").strip()
    phone    = request.form.get("From", "")  # e.g. whatsapp:+919876543210

    data    = get_store()
    session = get_session(data, phone)
    resp    = MessagingResponse()
    msg     = resp.message()

    text = incoming.lower()

    # ── Step 2: User is in a session (we already asked for name) ──────────────
    if session.get("state") == "awaiting_name":
        match_id = session["match_id"]
        match    = next(m for m in MATCHES if m["id"] == match_id)
        name     = incoming.strip()

        if not name or len(name) < 2:
            msg.body("❗ Please enter a valid name (at least 2 characters).")
            return str(resp)

        # Re-check availability (race condition safety)
        if slots_available(data, match_id) == 0:
            clear_session(data, phone)
            msg.body(
                f"😔 Sorry, the *{match['time']}* match just got fully booked while you were replying.\n\n"
                + build_menu(data)
            )
            return str(resp)

        if already_booked(data, match_id, phone):
            clear_session(data, phone)
            msg.body(f"ℹ️ You already have a slot for the *{match['time']}* match!")
            return str(resp)

        add_booking(data, match_id, phone, name)
        clear_session(data, phone)

        booked = get_match_bookings(data, match_id)
        slot_num = next(i+1 for i, b in enumerate(booked) if b["phone"] == phone)

        msg.body(
            f"✅ *Booking Confirmed!*\n\n"
            f"👤 Name: *{name}*\n"
            f"⏰ Time: *{match['time']}* – {match['label']}\n"
            f"📅 Date: *{format_sunday_display(data['week'])}*\n"
            f"🎫 Slot: *#{slot_num} of {MAX_SLOTS}*\n\n"
            f"See you on the ground! ⚽🏃"
        )
        return str(resp)

    # ── Step 1: Handle menu / match selection ─────────────────────────────────
    if text in ("hi", "hello", "hey", "menu", "start", "book", "1", "2", "3"):

        if text in ("1", "2", "3"):
            idx      = int(text) - 1
            match    = MATCHES[idx]
            match_id = match["id"]

            if slots_available(data, match_id) == 0:
                msg.body(
                    f"🔴 Sorry, the *{match['time']}* match is fully booked.\n\n"
                    + build_menu(data)
                )
                return str(resp)

            if already_booked(data, match_id, phone):
                msg.body(f"ℹ️ You already have a slot booked for the *{match['time']}* match!")
                return str(resp)

            set_session(data, phone, {"state": "awaiting_name", "match_id": match_id})
            msg.body(build_confirm(match, data["week"]))
        else:
            msg.body(build_menu(data))

    else:
        msg.body(
            "👋 Welcome to Ground Booking!\n\n"
            "Reply *menu* to see available Sunday matches and book your slot."
        )

    return str(resp)


# ─── Admin: view bookings ───────────────────────────────────────────────────────
@app.route("/admin/bookings")
def admin_bookings():
    data = get_store()
    result = {
        "week": data["week"],
        "matches": []
    }
    for m in MATCHES:
        result["matches"].append({
            "id": m["id"],
            "time": m["time"],
            "label": m["label"],
            "slots_available": slots_available(data, m["id"]),
            "bookings": get_match_bookings(data, m["id"])
        })
    return result


if __name__ == "__main__":
    app.run(debug=True, port=5000)
