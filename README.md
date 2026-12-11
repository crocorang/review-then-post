# review-then-post

review-then-post is a small Telegram bot that holds items for human approval before they reach a group, channel or topic. Other scripts drop posts, announcements, drafts or alerts as JSON files into an inbox folder. The bot DMs each item to you with Post, Skip and Edit buttons, and nothing is sent until you tap Post. It uses the Python standard library only and talks to the Telegram Bot API with long polling.

## How it works

1. A producer writes a JSON file into `inbox/` (see below).
2. The bot validates it, drops duplicates, and DMs it to the owner with **✅ Post**, **❌ Skip** and **✏️ Edit** buttons.
3. On Post, the bot sends the text and source link to the Telegram group, channel or topic bound to that item's topic label.
4. Every Saturday at 10:00 (in `REVIEWPOST_TZ`) the bot DMs a weekly draft built from the items posted in the last 7 days.

Guarantees:

- Nothing posts without a tap by the paired owner. Taps from anyone else are ignored.
- A double tap or a restart cannot post the same item twice (the item is marked posted before sending).
- Duplicates are rejected for 72 hours: same source URL (host lowercased, `utm_*` and tracking params, trailing slash and `twitter.com` vs `x.com` ignored) or text that is 85% or more similar.
- At most 15 approval DMs per day. Extra valid items wait and are sent the next day, oldest first.

## Setup

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy the token.
2. Add the bot to your group or channel as an admin (it needs to post, and to delete messages so it can remove your `/bind` command). For topic groups also give it "manage topics".
3. Configure:

   ```bash
   cp .env.example .env
   # edit .env: set REVIEWPOST_BOT_TOKEN (and REVIEWPOST_TZ if you want your own time zone)
   ```

4. Start it:

   ```bash
   ./run.sh start     # also: check (start if not running), stop, status
   ```

   Or run it in the foreground. Only `run.sh` reads `.env`, so load it first: `set -a; . ./.env; set +a; python3 bot.py`.
5. On first start the bot writes a one-time pair code to `state/pair_code.txt`. Open a private chat with your bot and send `/start <code>`. You are now the owner.
6. In the group or channel, send `/bind <topic>` once in each topic (or in the channel itself) you want to use. Built-in topic labels, used only for routing: `news`, `market`, `airdrops`, `unlocks_whales`, `hacks_security`, `x_algorithm`, `weekly_recap`, `general`. The text of an item can be any content. If the bot username is in the command (`/bind@your_bot news`) that works too.

Owner commands in the private chat: `/topics`, `/pending`, `/weekly`, `/help`.

## Drop an item

One JSON file per item in `inbox/`, name ending in `.json`. Write to a temp name first and rename, so the bot never reads a half-written file:

```bash
f=inbox/$(date +%s)-$RANDOM
printf '%s' '{"topic":"news","text":"...","source":"https://...","from_bot":"my-bot"}' > $f.tmp && mv $f.tmp $f.json
```

Format (see `examples/item.json`):

| field | rule |
|---|---|
| `topic` | one of the routing labels above except `general` |
| `text` | non-empty, max 600 characters |
| `source` | `http(s)://` URL of the original source |
| `from_bot` | free text, shown to the owner |

Invalid files move to `inbox/rejected/` with a `<file>.reason.txt`. Valid ones move to `inbox/processed/`.

## Tests

```bash
python3 -m unittest -v test_bot
```

The tests use a fake Telegram API and a temporary folder. They never touch the network or your real state.

## Files

- `bot.py`: the bot
- `run.sh`: start, check, stop, status helper
- `test_bot.py`: unit tests
- `.env.example`: configuration template
- `state/`, `inbox/`: created at runtime, gitignored (they hold your token, owner ID, group IDs and queued items)

## Security notes

- The token is read from the environment or a token file, and is masked in the bot's log output. Keep `.env` and `state/` out of git (already in `.gitignore`).
- If a token ever leaks, revoke it in @BotFather right away.

## License

MIT, see `LICENSE`. The copyright line is year-only; set the name you want before you publish.
