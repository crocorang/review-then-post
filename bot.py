#!/usr/bin/env python3
"""Telegram approval bot: queue items and post them only after the owner taps Post. Stdlib only. Raw Bot API long polling."""
import difflib, json, os, re, secrets, sys, time, urllib.request, urllib.error
from urllib.parse import urlsplit, parse_qsl, urlencode
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HOME = os.environ.get("REVIEWPOST_HOME") or os.path.dirname(os.path.abspath(__file__))
INBOX = os.path.join(HOME, "inbox")
REJECTED = os.path.join(INBOX, "rejected")
DONE = os.path.join(INBOX, "processed")
STATE_DIR = os.path.join(HOME, "state")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
PAIR_FILE = os.path.join(STATE_DIR, "pair_code.txt")
WEEKLY_DIR = os.path.join(STATE_DIR, "weekly")
try: TZ = ZoneInfo(os.environ.get("REVIEWPOST_TZ") or "UTC")  # e.g. REVIEWPOST_TZ=Europe/London
except ZoneInfoNotFoundError: sys.exit(f"REVIEWPOST_TZ={os.environ['REVIEWPOST_TZ']!r} is not a known IANA time zone (example: Europe/London)")
TOPICS = {"news": "News", "market": "Market", "airdrops": "Airdrops",
          "unlocks_whales": "Unlocks & Whales", "hacks_security": "Hacks & Security",
          "x_algorithm": "X Algorithm", "weekly_recap": "Weekly Recap", "general": "General"}
ITEM_TOPICS = set(TOPICS) - {"general"}
PRIORITY = {"hacks_security": 0, "x_algorithm": 1, "news": 2}
MAX_TEXT = 600
DUP_WINDOW = timedelta(hours=72)
DAILY_DM_CAP = 15
TRACKING = {"ref", "ref_src", "ref_url", "s", "t", "si", "fbclid", "gclid", "igshid", "mc_cid", "mc_eid", "cmpid"}
TOKEN = ""
S = {}

def log(*a):
    msg = " ".join(str(x) for x in a)
    if TOKEN: msg = msg.replace(TOKEN, "***")
    print(datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)

def load_token():
    t = os.environ.get("REVIEWPOST_BOT_TOKEN", "").strip()
    f = os.environ.get("REVIEWPOST_TOKEN_FILE")
    if not t and f and os.path.exists(f):
        t = rd(f).strip()
    return t

def api(method, **params):
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}",
                                 data=json.dumps(params).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=params.get("timeout", 0) + 15) as r:
            return json.load(r).get("result")
    except urllib.error.HTTPError as e:
        log("api error", method, e.code, e.read()[:300].decode("utf-8", "replace"))
    except Exception as e:
        log("api fail", method, type(e).__name__, e)
    return None

# ---------- state ----------
def load_state():
    global S
    S = json.loads(rd(STATE_FILE)) if os.path.exists(STATE_FILE) else {}
    for k, v in {"owner": None, "offset": 0, "bindings": {}, "items": {},
                 "editing": None, "last_weekly": None}.items():
        S.setdefault(k, v)

def save_state():
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f: json.dump(S, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)

def now(): return datetime.now(TZ)
def rd(p):
    with open(p, encoding="utf-8") as f: return f.read()
def wr(p, s):
    with open(p, "w", encoding="utf-8") as f: f.write(s)

# ---------- ingest ----------
def validate(d):
    if not isinstance(d, dict): return "not a JSON object"
    if d.get("topic") not in ITEM_TOPICS: return f"unknown topic: {d.get('topic')!r}"
    t = d.get("text")
    if not isinstance(t, str) or not t.strip(): return "text empty"
    if len(t) > MAX_TEXT: return f"text too long ({len(t)} > {MAX_TEXT})"
    if not isinstance(d.get("source"), str) or not re.match(r"^https?://\S+$", d["source"]):
        return "source must be http(s) URL"
    try: norm_url(d["source"])
    except ValueError: return "source is not a valid URL"
    return None

def ingest():
    os.makedirs(REJECTED, exist_ok=True); os.makedirs(DONE, exist_ok=True)
    changed = False
    for name in sorted(os.listdir(INBOX)):
        p = os.path.join(INBOX, name)
        if not name.endswith(".json") or name.startswith(".") or not os.path.isfile(p): continue
        try: d = json.loads(rd(p)); err = validate(d)
        except Exception as e: d, err = None, f"bad JSON: {e}"
        if err:
            os.replace(p, os.path.join(REJECTED, name))
            wr(os.path.join(REJECTED, name + ".reason.txt"), err + "\n")
            log("rejected", name, err); continue
        dup = find_dup(d)
        if dup:
            os.replace(p, os.path.join(REJECTED, name))
            wr(os.path.join(REJECTED, name + ".reason.txt"), f"duplicate of {dup}\n")
            log("duplicate", name, dup); continue
        iid = now().strftime("%y%m%d%H%M%S") + secrets.token_hex(2)
        S["items"][iid] = {"topic": d["topic"], "text": d["text"].strip(), "source": d["source"],
                           "from_bot": str(d.get("from_bot", "?")), "file": name,
                           "status": "pending", "dm_id": None, "added": now().isoformat()}
        os.replace(p, os.path.join(DONE, name))
        changed = True; log("ingested", iid, name)
    if changed: save_state()
    if S["owner"]:
        for iid in queued():  # FIFO, capped per local day (REVIEWPOST_TZ)
            if dms_today() >= DAILY_DM_CAP: break
            show_item(iid)

def norm_url(u):
    p = urlsplit(u.strip())
    host = p.netloc.lower().split("@")[-1]
    host = re.sub(r"^(www|mobile|m)\.", "", host)
    path = p.path.rstrip("/")
    if host in ("twitter.com", "x.com"): host, q, path = "x.com", "", path.lower()
    else: q = urlencode(sorted((k, v) for k, v in parse_qsl(p.query) if not k.lower().startswith("utm_") and k.lower() not in TRACKING))
    return host + path + ("?" + q if q else "")

def norm_text(t): return " ".join(re.sub(r"[^\w$%.]+", " ", t.lower()).split())  # \w keeps non-ASCII letters (Turkish, CJK, Cyrillic)

def find_dup(d):
    src, txt, cut = norm_url(d["source"]), norm_text(d["text"]), now() - DUP_WINDOW
    for iid, it in S["items"].items():
        if datetime.fromisoformat(it["added"]) < cut: continue
        if norm_url(it["source"]) == src: return iid
        if difflib.SequenceMatcher(None, norm_text(it["text"]), txt).ratio() >= 0.85: return iid
    return None

def queued(): return [i for i, it in S["items"].items() if it["status"] == "pending" and not it["dm_id"] and not it.get("dm_day")]
def dms_today():
    day = now().date().isoformat()
    return sum(1 for it in S["items"].values() if it.get("dm_day") == day)

# ---------- owner DMs ----------
def dm(text, **kw): return api("sendMessage", chat_id=S["owner"], text=text, **kw)

def item_text(it):
    return f"[{TOPICS[it['topic']]}] ({it['from_bot']})\n\n{it['text']}\n\n🔗 {it['source']}"

def show_item(iid):
    it = S["items"][iid]
    kb = {"inline_keyboard": [[{"text": "✅ Post", "callback_data": f"ok:{iid}"},
                               {"text": "❌ Skip", "callback_data": f"no:{iid}"},
                               {"text": "✏️ Edit", "callback_data": f"ed:{iid}"}]]}
    r = dm(item_text(it), reply_markup=kb, disable_web_page_preview=True)
    if r:
        it["dm_id"] = r["message_id"]; it.setdefault("dm_day", now().date().isoformat()); save_state()

def close_dm(it, label):
    if it["dm_id"]:
        api("editMessageText", chat_id=S["owner"], message_id=it["dm_id"],
            text=f"{label}\n\n{item_text(it)}", disable_web_page_preview=True)

def on_callback(cq):
    api("answerCallbackQuery", callback_query_id=cq["id"])
    if cq["from"]["id"] != S["owner"]: return
    act, _, iid = cq.get("data", "").partition(":")
    it = S["items"].get(iid)
    if not it: return
    if it["status"] != "pending":
        dm("This item was already handled."); return
    if act == "ok":
        b = S["bindings"].get(it["topic"])
        if not b:
            dm(f"{TOPICS[it['topic']]} is not bound. In the group, send /bind {it['topic']} in that topic, then tap Post again.")
            return
        it["status"] = "posted"; it["posted_at"] = now().isoformat(); save_state()  # mark first: at most once
        kw = {"message_thread_id": b["thread_id"]} if b.get("thread_id") else {}
        r = api("sendMessage", chat_id=b["chat_id"], text=f"{it['text']}\n\n🔗 {it['source']}", **kw)
        if not r:
            it["status"] = "pending"; it.pop("posted_at"); save_state()
            dm("Could not send. Is the bot an admin in the group? Try again."); return
        it["post_id"] = r["message_id"]; save_state()
        close_dm(it, "✅ Posted"); log("posted", iid, it["topic"])
    elif act == "no":
        it["status"] = "skipped"; save_state(); close_dm(it, "❌ Skipped"); log("skipped", iid)
    elif act == "ed":
        S["editing"] = iid; save_state(); dm("Send the new text and I will update it.")

def on_message(m):
    text = (m.get("text") or "").strip()
    uid = m.get("from", {}).get("id")
    chat = m["chat"]
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower(); arg = arg.strip()
    if chat["type"] == "private":
        if not S["owner"]:
            code = rd(PAIR_FILE).strip() if os.path.exists(PAIR_FILE) else None
            if cmd == "/start" and code and arg == code:
                S["owner"] = chat["id"]; save_state(); os.remove(PAIR_FILE)
                dm("Paired. You are the owner. Bind the group by sending /bind <topic> in each topic. /help")
                log("owner paired"); ingest()
            return
        if uid != S["owner"]: return
        if cmd == "/topics":
            lines = [f"{k}: {'✅' if k in S['bindings'] else 'no'}" for k in TOPICS]
            dm("Bound topics:\n" + "\n".join(lines))
        elif cmd == "/weekly": weekly()
        elif cmd == "/pending":
            q = queued(); p = [i for i, it in S["items"].items() if it["status"] == "pending" and i not in q]
            dm(f"Pending: {len(p)}\nQueued (daily cap {DAILY_DM_CAP}, will arrive tomorrow): {len(q)}")
            for i in p: show_item(i)
        elif cmd in ("/start", "/help"):
            dm("Commands:\n/topics bound topics\n/pending show pending again\n/weekly weekly draft\nIn the group: /bind <topic>\nTopics: " + ", ".join(TOPICS))
        elif S["editing"] and text and not text.startswith("/"):
            it = S["items"].get(S["editing"]); S["editing"] = None
            if it and it["status"] == "pending":
                close_dm(it, "✏️ Edited")
                it["text"] = text[:MAX_TEXT]; it["dm_id"] = None; save_state()
                show_item([k for k, v in S["items"].items() if v is it][0])
            else: save_state()
        return
    # group
    if uid != S["owner"] or cmd != "/bind": return
    if arg not in TOPICS:
        dm(f"Unknown topic: {arg}. Options: {', '.join(TOPICS)}"); return
    tid = m.get("message_thread_id") if m.get("is_topic_message") else None
    S["bindings"][arg] = {"chat_id": chat["id"], "thread_id": tid}; save_state()
    api("deleteMessage", chat_id=chat["id"], message_id=m["message_id"])
    dm(f"{TOPICS[arg]} bound ({chat.get('title', '')}).")
    log("bound", arg, chat["id"], tid)

# ---------- weekly ----------
def compile_weekly(end=None):
    end = end or now(); start = end - timedelta(days=7)
    posted = [it for it in S["items"].values() if it["status"] == "posted"
              and start <= datetime.fromisoformat(it["posted_at"]) <= end]
    posted.sort(key=lambda it: (PRIORITY.get(it["topic"], 9), -len(it["text"])))
    nbig = 3 if len(posted) <= 13 else min(5, len(posted) - 10)
    big, quick = posted[:nbig], posted[nbig:nbig + 10]
    out = [f"# Weekly draft: {end:%d.%m.%Y}", "", f"_{len(posted)} items this week_", "", "## Highlights", ""]
    for n, it in enumerate(big, 1):
        out += [f"### {n}. [{TOPICS[it['topic']]}] {it['text'].splitlines()[0][:90]}", "", it["text"], "",
                f"Source: {it['source']}", "", "**Editor take:** _to write_", ""]
    if quick:
        out += ["## Quick hits", ""]
        out += [f"- [{TOPICS[it['topic']]}] {' '.join(it['text'].split())} ([source]({it['source']}))" for it in quick]
    return "\n".join(out).rstrip() + "\n"

def split(text, n=4096):
    parts, cur = [], ""
    for line in text.splitlines(keepends=True):
        for i in range(0, len(line), n):
            chunk = line[i:i + n]
            if len(cur) + len(chunk) > n: parts.append(cur); cur = ""
            cur += chunk
    return [p for p in parts + [cur] if p]

def weekly():
    md = compile_weekly()
    os.makedirs(WEEKLY_DIR, exist_ok=True)
    path = os.path.join(WEEKLY_DIR, f"{now():%Y-%m-%d}.md")
    wr(path, md)
    dm("📬 Weekly draft:")
    for p in split(md): dm(p, disable_web_page_preview=True)
    log("weekly", path)

def maybe_weekly():
    t = now()
    if t.weekday() == 5 and t.hour >= 10 and S["last_weekly"] != t.date().isoformat() and S["owner"]:
        S["last_weekly"] = t.date().isoformat(); save_state(); weekly()

# ---------- main ----------
def handle(u):
    if "callback_query" in u: on_callback(u["callback_query"])
    elif "message" in u: on_message(u["message"])

def main():
    global TOKEN
    TOKEN = load_token()
    if not TOKEN: sys.exit("no token: set REVIEWPOST_BOT_TOKEN or REVIEWPOST_TOKEN_FILE")
    load_state()
    if not S["owner"] and not os.path.exists(PAIR_FILE):
        os.makedirs(STATE_DIR, exist_ok=True)
        wr(PAIR_FILE, secrets.token_hex(4) + "\n")
        log("pair code written to", PAIR_FILE)
    log("started")
    while True:
        try:
            ingest(); maybe_weekly()
            ups = api("getUpdates", offset=S["offset"], timeout=25,
                      allowed_updates=["message", "callback_query"]) or []
            for u in ups:
                S["offset"] = u["update_id"] + 1; save_state()
                handle(u)
            if not ups: time.sleep(1)
        except Exception as e:
            log("loop error", type(e).__name__, e); time.sleep(5)

if __name__ == "__main__":
    main()
