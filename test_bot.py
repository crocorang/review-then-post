import json, os, sys, tempfile, unittest
from datetime import datetime, timedelta
HOME = tempfile.mkdtemp(); os.environ["REVIEWPOST_HOME"] = HOME
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot

OWNER, GROUP = 111, -100999
calls = []
def fake_api(method, **p):
    calls.append((method, p)); return {"message_id": len(calls)}
bot.api = fake_api

def drop(name, d):
    os.makedirs(bot.INBOX, exist_ok=True)
    with open(os.path.join(bot.INBOX, name), "w") as f: f.write(d if isinstance(d, str) else json.dumps(d))

def tap(act, iid): bot.handle({"callback_query": {"id": "c", "from": {"id": OWNER}, "data": f"{act}:{iid}"}})
def sent(method="sendMessage"): return [p for m, p in calls if m == method]

class T(unittest.TestCase):
    def setUp(self):
        calls.clear(); bot.S = {}
        if os.path.exists(bot.STATE_FILE): os.remove(bot.STATE_FILE)
        bot.load_state(); bot.S["owner"] = OWNER
        import shutil; shutil.rmtree(bot.INBOX, ignore_errors=True)

    def item(self, topic="news", text=None, src=None):
        n = len(bot.S["items"]); text = text or f"Item number {n} " + "abcdefghij"[n] * 30; src = src or f"https://example.com/{n}"
        drop(f"{topic}{len(bot.S['items'])}.json", {"topic": topic, "text": text, "source": src, "from_bot": "t"})
        bot.ingest(); return list(bot.S["items"])[-1]

    def test_validation(self):
        drop("a.json", {"topic": "memes", "text": "x", "source": "https://a"})
        drop("b.json", {"topic": "news", "text": "", "source": "https://a"})
        drop("c.json", {"topic": "news", "text": "x" * 601, "source": "https://a"})
        drop("d.json", {"topic": "news", "text": "ok", "source": "ftp://a"})
        drop("e.json", "{not json")
        drop("g.json", {"topic": "news", "text": "ok", "source": "http://[bad"})  # urlsplit raises ValueError
        drop("f.json.tmp", "{}")
        bot.ingest()
        rej = sorted(f for f in os.listdir(bot.REJECTED) if f.endswith(".json"))
        self.assertEqual(rej, ["a.json", "b.json", "c.json", "d.json", "e.json", "g.json"])
        self.assertIn("unknown topic", bot.rd(os.path.join(bot.REJECTED, "a.json.reason.txt")))
        self.assertEqual(bot.S["items"], {})
        self.assertTrue(os.path.exists(os.path.join(bot.INBOX, "f.json.tmp")))  # tmp ignored

    def test_pairing(self):
        bot.S["owner"] = None; bot.wr(bot.PAIR_FILE, "abc123\n")
        bot.handle({"message": {"message_id": 1, "text": "/start wrong", "from": {"id": 5}, "chat": {"id": 5, "type": "private"}}})
        self.assertIsNone(bot.S["owner"])
        bot.handle({"message": {"message_id": 2, "text": "/start abc123", "from": {"id": OWNER}, "chat": {"id": OWNER, "type": "private"}}})
        self.assertEqual(bot.S["owner"], OWNER); self.assertFalse(os.path.exists(bot.PAIR_FILE))

    def test_dm_buttons_and_post_thread(self):
        iid = self.item("hacks_security")
        dm = sent()[-1]; self.assertEqual(dm["chat_id"], OWNER)
        self.assertEqual([b["text"] for b in dm["reply_markup"]["inline_keyboard"][0]], ["✅ Post", "❌ Skip", "✏️ Edit"])
        tap("ok", iid)  # not bound yet
        self.assertEqual(bot.S["items"][iid]["status"], "pending")
        self.assertIn("is not bound", sent()[-1]["text"])
        bot.handle({"message": {"message_id": 77, "text": "/bind@bot hacks_security", "from": {"id": OWNER},
                                "chat": {"id": GROUP, "type": "supergroup", "title": "Updates"},
                                "message_thread_id": 42, "is_topic_message": True}})
        self.assertEqual(bot.S["bindings"]["hacks_security"], {"chat_id": GROUP, "thread_id": 42})
        self.assertEqual(sent("deleteMessage")[-1], {"chat_id": GROUP, "message_id": 77})
        tap("ok", iid)
        post = [p for p in sent() if p["chat_id"] == GROUP]
        self.assertEqual(len(post), 1); self.assertEqual(post[0]["message_thread_id"], 42)
        self.assertIn("https://example.com/0", post[0]["text"])
        self.assertIn("✅ Posted", sent("editMessageText")[-1]["text"])

    def test_double_tap_and_restart(self):
        bot.S["bindings"]["news"] = {"chat_id": GROUP, "thread_id": 7}
        iid = self.item("news")
        tap("ok", iid); tap("ok", iid)
        bot.load_state(); tap("ok", iid)  # simulate restart
        self.assertEqual(len([p for p in sent() if p["chat_id"] == GROUP]), 1)

    def test_stranger_ignored(self):
        bot.S["bindings"]["news"] = {"chat_id": GROUP, "thread_id": 7}
        iid = self.item("news")
        bot.handle({"callback_query": {"id": "c", "from": {"id": 999}, "data": f"ok:{iid}"}})
        bot.handle({"message": {"message_id": 1, "text": "/bind news", "from": {"id": 999}, "chat": {"id": -5, "type": "supergroup"}}})
        self.assertEqual(bot.S["items"][iid]["status"], "pending")
        self.assertEqual(bot.S["bindings"]["news"]["chat_id"], GROUP)

    def test_skip_and_edit(self):
        bot.S["bindings"]["market"] = {"chat_id": GROUP, "thread_id": 9}
        a = self.item("market", "ETH gas hits a yearly low on mainnet."); tap("no", a)
        self.assertEqual(bot.S["items"][a]["status"], "skipped")
        b = self.item("market", "Solana validators vote on a new fee split."); tap("ed", b)
        self.assertIn("Send the new text", sent()[-1]["text"])
        bot.handle({"message": {"message_id": 3, "text": "new better text", "from": {"id": OWNER}, "chat": {"id": OWNER, "type": "private"}}})
        self.assertEqual(bot.S["items"][b]["text"], "new better text")
        self.assertIn("reply_markup", sent()[-1])  # buttons re-shown
        tap("ok", b)
        self.assertTrue([p for p in sent() if p["chat_id"] == GROUP][-1]["text"].startswith("new better text"))

    def test_weekly(self):
        t = bot.now()
        topics = ["market", "news", "hacks_security", "x_algorithm", "airdrops", "unlocks_whales"] * 3
        for n, tp in enumerate(topics[:15]):
            bot.S["items"][str(n)] = {"topic": tp, "text": f"{tp} item {n} " + "x" * n, "source": f"https://s/{n}",
                                      "from_bot": "t", "status": "posted", "dm_id": 1, "posted_at": (t - timedelta(days=1)).isoformat()}
        bot.S["items"]["old"] = dict(bot.S["items"]["0"], posted_at=(t - timedelta(days=9)).isoformat())
        bot.S["items"]["skip"] = dict(bot.S["items"]["0"], status="skipped")
        md = bot.compile_weekly()
        big = md.split("## Quick hits")[0]
        self.assertEqual(big.count("**Editor take:** _to write_"), 5)
        self.assertIn("### 1. [Hacks & Security]", big)
        quick = [l for l in md.splitlines() if l.startswith("- [")]
        self.assertEqual(len(quick), 10)
        self.assertRegex(quick[0], r"^- \[[^\]]+\] .+ \(\[source\]\(https://s/\d+\)\)$")
        bot.weekly()
        self.assertTrue(os.path.exists(os.path.join(bot.WEEKLY_DIR, f"{t:%Y-%m-%d}.md")))
        self.assertTrue(all(p["chat_id"] == OWNER for p in sent()))  # never posted to group
        self.assertTrue(all(len(p) <= 4096 for p in bot.split("a" * 5000 + "\n" + "b" * 100)))
        print("\n----- weekly sample -----\n" + md[:900])

    def test_norm_url(self):
        n = bot.norm_url
        self.assertEqual(n("https://twitter.com/a/status/1?s=20&t=x"), n("https://X.com/a/status/1/"))
        self.assertEqual(n("https://www.Site.com/p/?utm_source=x&utm_medium=y&id=5"), n("http://site.com/p?id=5"))
        self.assertNotEqual(n("https://site.com/p?id=5"), n("https://site.com/p?id=6"))

    def test_dedupe(self):
        a = self.item("news", "The FOO update goes live today.", "https://x.com/binance/status/9")
        drop("u.json", {"topic": "news", "text": "Totally different words here.", "source": "https://twitter.com/Binance/status/9?s=46&utm_source=tg", "from_bot": "b"})
        drop("t.json", {"topic": "market", "text": "The $FOO update goes live, today!", "source": "https://other.com/foo", "from_bot": "c"})
        drop("ok.json", {"topic": "news", "text": "The BAR checklist is on the roadmap.", "source": "https://other.com/bar", "from_bot": "c"})
        bot.ingest()
        self.assertEqual(len(bot.S["items"]), 2)
        for f in ("u.json", "t.json"):
            self.assertEqual(bot.rd(os.path.join(bot.REJECTED, f + ".reason.txt")).strip(), f"duplicate of {a}")
        bot.S["items"][a]["added"] = (bot.now() - timedelta(hours=73)).isoformat()  # outside window
        drop("u2.json", {"topic": "news", "text": "Totally different words here.", "source": "https://x.com/binance/status/9", "from_bot": "b"})
        bot.ingest(); self.assertEqual(len(bot.S["items"]), 3)

    def test_dedupe_non_latin_text(self):
        # text with no ASCII letters used to normalize to "" and every such item matched the last one
        self.item("news", "比特币突破十万美元", "https://example.com/zh1")
        self.item("news", "以太坊现货获批", "https://example.com/zh2")
        self.item("news", "Bitcoin bugün şimdiye kadarki en yüksek seviyeye çıktı", "https://example.com/tr1")
        self.item("news", "Ethereum ETF onayı sonunda geldi, piyasa coştu", "https://example.com/tr2")
        self.assertEqual(len(bot.S["items"]), 4)
        drop("same.json", {"topic": "news", "text": "比特币突破十万美元", "source": "https://example.com/zh3", "from_bot": "b"})
        bot.ingest(); self.assertEqual(len(bot.S["items"]), 4)  # a real repeat is still caught

    def test_daily_cap(self):
        for n in range(18):
            drop(f"c{n:02}.json", {"topic": "news", "text": f"Unique item {n} " + chr(97 + n) * 40, "source": f"https://s.com/{n}", "from_bot": "b"})
        bot.ingest()
        self.assertEqual(len([p for p in sent() if "reply_markup" in p]), 15)
        q = bot.queued(); self.assertEqual(len(q), 3)
        self.assertEqual([bot.S["items"][i]["file"] for i in q], ["c15.json", "c16.json", "c17.json"])  # FIFO
        bot.handle({"message": {"message_id": 5, "text": "/pending", "from": {"id": OWNER}, "chat": {"id": OWNER, "type": "private"}}})
        self.assertIn("Queued", [p["text"] for p in sent() if "Pending" in p["text"]][-1])
        self.assertIn(": 3", [p["text"] for p in sent() if "Pending" in p["text"]][-1])
        calls.clear(); bot.ingest(); self.assertEqual(sent(), [])  # still capped today
        real_now = bot.now
        bot.now = lambda: real_now() + timedelta(days=1)
        try: bot.ingest()
        finally: bot.now = real_now
        self.assertEqual(len(sent()), 3); self.assertEqual(bot.queued(), [])
        self.assertIn("Unique item 15", sent()[0]["text"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
