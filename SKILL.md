---
name: pocketdir
description: Share a folder on this computer as a temporary web link the user can open on their phone, using a free Cloudflare quick tunnel. Use when the user asks to start, stop or check a file server, or wants to browse, view or download this computer's files from a phone or another device ("start a file server at DIR", "let me see the files on my phone", "파일 서버 열어줘", "폰에서 파일 보고 싶어").
---

# pocketdir

`pocketdir.py`, next to this file, serves one folder read-only at a random `trycloudflare.com` address with a secret in the link. It needs Python 3.8+ and no Cloudflare account.

```
python "<this skill's folder>/pocketdir.py" start "<folder>"
python "<this skill's folder>/pocketdir.py" status
python "<this skill's folder>/pocketdir.py" stop
```

Use `python3` where `python` is missing. On Windows, if `python` prints only "Python" or opens the Store, that is a stub: use a real interpreter's full path (`where.exe python` lists them).

## Starting

1. Share only a folder the user named, or the current project if they said "here". Never widen it. If it is a home folder, a whole drive, or holds credentials, say what would be exposed and ask first.
2. Run `start` with a 5 minute timeout. It returns once the link works and keeps serving in the background, so do not run it as a background task. The first run may download `cloudflared` (tens of MB) from Cloudflare's GitHub releases and checks its SHA-256.
3. Give the user the whole URL as a clickable link, say when it stops, and say that anyone with the link can read the folder. Put the link only in your reply to the user.

Options: `--minutes N` (default 120, at most 1440). `--hidden` also shares names starting with a dot, such as `.env` and `.git`; use it only when the user asks for those files.

## Stopping

`stop` ends every share. Links also die when the time is up or the computer restarts; each start makes a new link.

## If it fails

- The link does not open at first: a new address can take up to a minute to work. Reload before restarting.
- "The tunnel did not start": show the user the log lines it printed. Quick tunnels are rate limited (error 429), so wait a few minutes rather than retrying in a loop.
- The link stops working early: the computer may have gone to sleep.
