# Telegram Alerts Setup

Each scheduled scan sends its result to Telegram with `scripts/notify_telegram.py`:

- **🟢 GOLDEN TRADE**: a grade A setup (full size). Rings.
- **🟡 Setup**: a grade B setup (half size). Rings.
- **No trade**, paper-only (grade C) or watch-only pre-open scans, and market-closed notes: delivered silently.

## 1. Create the bot

1. In Telegram, open a chat with **@BotFather** (check for the blue verified tick).
2. Send `/newbot`, choose a display name (e.g. `Momentum Desk`) and a username ending in `bot` (e.g. `milad_momentum_desk_bot`).
3. BotFather replies with an HTTP API token like `123456789:AA...`. Treat it like a password: anyone with it can post as the bot. Don't paste it into a chat, a repo or a scheduled task's prompt.
4. Optional: `/setdescription` and `/setuserpic` for the bot; `/setjoingroups` → Disable, so nobody can add it to groups.

## 2. Find your chat id

1. Open your new bot in Telegram and press **Start** (or send it any message).
2. In a browser, open `https://api.telegram.org/bot<TOKEN>/getUpdates` with your token in place of `<TOKEN>`.
3. Find `"chat":{"id":123456789,...}`. That number is your chat id. (For a group, add the bot to the group, send a message there, and use the group's negative id.)

## 3. Give the token to the scheduled scans

The scans run in a Claude cloud environment. Store the values there, not in the repo:

1. Open [claude.ai/code](https://claude.ai/code), open the environment the Momentum scan scheduled tasks use (the environment picker in a task's editor shows which; usually **Default**), and select its settings icon.
2. In **Environment variables** add:
   ```text
   TELEGRAM_BOT_TOKEN=123456789:AA...
   TELEGRAM_CHAT_ID=123456789
   ```
3. If **Network access** is **Limited**, add `api.telegram.org` to **Allowed domains** (keep **Allow package managers** checked).
4. Save. New scan runs pick the values up; sessions already running keep the old values.

Anyone who can use that environment can read its variables, so keep it personal. If the token ever leaks, send `/revoke` to @BotFather and replace the variable.

## 4. Test

From a cloud session in that environment:

```bash
python3 skills/momentum-desk-daytrade/scripts/notify_telegram.py --test
```

`telegram: sent` means it works. `not configured` means the variables didn't reach the session (start a new one). `FAILED - Unauthorized` is a wrong token; `chat not found` means the chat id is wrong or you haven't pressed Start in the bot chat.

To preview a scan message without sending: `notify_telegram.py --scan-json work/scan.json --dry-run`.
