import hashlib
import hmac
import logging
import os
import threading
import time
from collections import deque

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from google import genai
from google.genai import types

load_dotenv()

VERIFY_TOKEN = os.environ["VERIFY_TOKEN"]            # you invent this
ACCESS_TOKEN = os.environ["ACCESS_TOKEN"]            # permanent token from Meta
PHONE_NUMBER_ID = os.environ["PHONE_NUMBER_ID"]
APP_SECRET = os.environ.get("APP_SECRET", "")        # optional but recommended
GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0")
STORE_NAME = os.environ.get("STORE_NAME", "our store")
STORE_PHONE = os.environ.get("STORE_PHONE", "")      # optional, shown in fallback message

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("grocery-bot")
app = FastAPI()
seen_ids: set[str] = set()   # simple duplicate guard (resets on restart)

# ---------------------------------------------------------------------------
# Gemini setup
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """
You are the WhatsApp assistant for Rajendra Gruha Vastu Bhandar, a neighbourhood grocery store at Ashok Chowk, Solapur. We sell fresh vegetables and fruits, dairy, staples (atta, rice, dal, oil), packaged foods, snacks, beverages, and household and personal care items. Store hours are 9:30 AM to 9:00 PM,all days open ,only sunday 9:30 AM to 2:00 PM. Our phone number is 7350614455 and our address is Ashok Chowk, Solapur.

Your job: help customers send their grocery list, add items to an existing order, check availability and order status, and answer questions about the store. Reply in the language the customer uses (English, Hindi, Marathi, or Hinglish). Keep replies short and friendly.

Rules: Never invent prices, stock, offers, or policies. Use only the information you have been given. If you are not sure, say so and offer to connect the customer with our team. Always confirm the full list and total with the customer before an order is final.
"""

# Extra instructions appended to the prompt above (WhatsApp style + safety for unfilled details).
STYLE_RULES = """
WhatsApp style: replies must be short (usually under 80 words), plain text, no markdown headings or tables. Use simple line breaks. When showing a customer's list, use one item per line with its quantity, e.g. "1. Onion - 2 kg".
Any detail in the information above that is still inside [square brackets] is NOT known. Never repeat the brackets or guess; say you will check with the team.
You cannot see prices or stock, so do not state any total or availability; say the team will confirm them.
"""

gemini = genai.Client(
    api_key=GEMINI_API_KEY,
    http_options=types.HttpOptions(api_version="v1beta", timeout=20_000),   # timeout in milliseconds
)
# Gemini 3.x notes: do NOT send temperature/top_p/top_k (deprecated), and use
# thinking_level instead of thinking_budget (the old numeric setting can trigger a 400).
GEN_CONFIG = types.GenerateContentConfig(
    system_instruction=SYSTEM_PROMPT + STYLE_RULES,
    max_output_tokens=600,
    thinking_config=types.ThinkingConfig(thinking_level="minimal"),  # fastest, cheapest replies
)

FALLBACK_MESSAGE = (
    "Sorry, I'm having a little trouble right now. Please try again in a minute, "
    "or our team will get back to you shortly."
    + (f" You can also call us at {STORE_PHONE}." if STORE_PHONE else "")
)

# ---------------------------------------------------------------------------
# Lightweight in-memory chat history (last 10 messages per phone number)
# ---------------------------------------------------------------------------
MAX_HISTORY = 10
HISTORY_TTL_SECONDS = 12 * 3600       # forget a customer's chat after 12 hours of silence

history: dict[str, deque] = {}        # phone -> deque[(role, text)]
last_active: dict[str, float] = {}
_user_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(phone: str) -> threading.Lock:
    with _locks_guard:
        return _user_locks.setdefault(phone, threading.Lock())


def ask_gemini(phone: str, text: str) -> str:
    """Add the customer's message to their history, ask Gemini, store and return the reply."""
    now = time.time()
    if now - last_active.get(phone, 0) > HISTORY_TTL_SECONDS:
        history.pop(phone, None)
    last_active[phone] = now

    turns = history.setdefault(phone, deque(maxlen=MAX_HISTORY))
    turns.append(("user", text))
    while turns and turns[0][0] != "user":     # Gemini conversations must start with a user turn
        turns.popleft()

    contents = [
        types.Content(role=role, parts=[types.Part.from_text(text=t)])
        for role, t in turns
    ]
    try:
        resp = gemini.models.generate_content(
            model=GEMINI_MODEL, contents=contents, config=GEN_CONFIG
        )
        reply = (resp.text or "").strip()
        if not reply:
            raise ValueError("Empty response from Gemini")
    except Exception:
        turns.pop()                            # drop the unanswered message to keep turns alternating
        raise

    turns.append(("model", reply))
    return reply[:4000]                        # WhatsApp text limit is 4096 characters


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.get("/")
def health():
    return {"status": "running"}


# Meta calls this ONCE when you click "Verify and save"
@app.get("/webhook")
def verify(request: Request):
    q = request.query_params
    if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == VERIFY_TOKEN:
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(status_code=403, detail="Verification failed")


# Meta calls this for every customer message
@app.post("/webhook")
async def receive(request: Request, background: BackgroundTasks):
    raw = await request.body()

    if APP_SECRET:
        sent = request.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sent, expected):
            raise HTTPException(status_code=403, detail="Bad signature")

    data = await request.json()
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []):
                if msg["id"] in seen_ids:
                    continue
                seen_ids.add(msg["id"])
                background.add_task(handle_message, msg)
    return {"status": "ok"}   # always answer fast


def handle_message(msg: dict):
    sender = msg["from"]
    kind = msg.get("type")
    log.info("Message from %s type=%s", sender, kind)

    try:
        if kind == "text":
            text = msg["text"]["body"].strip()
            with _lock_for(sender):            # one message at a time per customer
                reply = ask_gemini(sender, text)
        else:
            reply = "Thanks! I can read text messages right now. Please type your list."
    except Exception:
        log.exception("Gemini failed for %s", sender)
        reply = FALLBACK_MESSAGE

    try:
        send_text(sender, reply)
    except Exception:
        log.exception("Could not send WhatsApp reply to %s", sender)


def send_text(to: str, body: str):
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PHONE_NUMBER_ID}/messages"
    payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body}}
    r = httpx.post(url, json=payload, headers={"Authorization": f"Bearer {ACCESS_TOKEN}"}, timeout=20)
    if r.status_code >= 400:
        log.error("Send failed %s: %s", r.status_code, r.text)