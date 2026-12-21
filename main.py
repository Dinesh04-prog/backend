import hashlib
import hmac
import logging
import os

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

load_dotenv()

VERIFY_TOKEN = os.environ["VERIFY_TOKEN"]            # you invent this (Step 2)
ACCESS_TOKEN = os.environ["ACCESS_TOKEN"]            # permanent token from Meta
PHONE_NUMBER_ID = os.environ["PHONE_NUMBER_ID"]
APP_SECRET = os.environ.get("APP_SECRET", "")        # optional but recommended
GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0")
STORE_NAME = os.environ.get("STORE_NAME", "our store")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("grocery-bot")
app = FastAPI()
seen_ids: set[str] = set()   # simple duplicate guard (resets on restart)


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

    if kind == "text":
        text = msg["text"]["body"].strip()
        # --- Replace this block with your grocery logic later ---
        reply = (
            f"Welcome to {STORE_NAME}! \U0001F44B\n\n"
            f"I received your message:\n{text}\n\n"
            "Soon I will turn lists like this into an order. For now, our team will confirm it."
        )
    else:
        reply = f"Thanks! I can read text messages right now. Please type your list."
    send_text(sender, reply)


def send_text(to: str, body: str):
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PHONE_NUMBER_ID}/messages"
    payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body}}
    r = httpx.post(url, json=payload, headers={"Authorization": f"Bearer {ACCESS_TOKEN}"}, timeout=20)
    if r.status_code >= 400:
        log.error("Send failed %s: %s", r.status_code, r.text)
