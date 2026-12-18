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

Open Momentum Desk, go to the **Rules** tab, and fill in **Telegram alerts** (bot token and chat id), then **Save Telegram details**. They are stored in the app's private database (`settings/telegram`, readable only by you and your scheduled scans) and the token is never shown again; **Remove** deletes them.

Scheduled scans read that document with `db_get` and `as_file: true`, so the token never appears in a transcript, and pass the file to `notify_telegram.py --settings-file`. A Claude Code session whose cloud environment sets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` uses those instead.

If the token ever leaks, send `/revoke` to @BotFather and save the new one.

## 4. Test

From a session that has the details (environment variables or the saved settings file):

```bash
python3 skills/momentum-desk-daytrade/scripts/notify_telegram.py --test --settings-file work/telegram.txt
```

`telegram: sent` means it works. `not configured` means neither the variables nor the saved app settings were found. `FAILED - Unauthorized` is a wrong token; `chat not found` means the chat id is wrong or you haven't pressed Start in the bot chat.

To preview a scan message without sending: `notify_telegram.py --scan-json work/scan.json --dry-run`.
