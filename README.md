# pocketdir

A Claude Code skill that lets you browse a folder on your computer from your
phone. Made for when you drive Claude Code remotely and cannot see the files.

> start a file server at ~/projects/foo

Claude replies with a temporary `https://….trycloudflare.com/…` link. Open it to
browse the folder, view files and download them. Say "stop the file server" when
you are done.

It is free, and needs no Cloudflare account and no domain.

## Install

You need Python 3.8 or newer.

macOS, Linux, Git Bash:

```sh
git clone https://github.com/brianlim0528/pocketdir ~/.claude/skills/pocketdir
```

Windows PowerShell:

```powershell
git clone https://github.com/brianlim0528/pocketdir "$HOME\.claude\skills\pocketdir"
```

If `cloudflared` is not installed, the first start downloads it (tens of MB) from
Cloudflare's official GitHub releases into `~/.cache/pocketdir` and checks its
SHA-256.

## Safety

- **Anyone with the link can read the folder.** The link contains a random
  secret, and a request without it gets a 404. Treat it like a password.
- Read-only: nothing can be uploaded, changed or deleted.
- Only the chosen folder is served. Links that lead outside it are blocked.
- Names starting with a dot, such as `.env` and `.git`, are left out unless you
  ask for them. Other files with secrets in them are not detected.
- It stops by itself after 2 hours (you can ask for up to 24).
- Traffic passes through Cloudflare, which handles the HTTPS connection.

## Without Claude

```sh
python pocketdir.py start DIR [--minutes 120] [--hidden]
python pocketdir.py status
python pocketdir.py stop
```

Tested on Windows 11. macOS and Linux are supported in the code but not tested yet.

Tests: `python -m unittest test_pocketdir`

Not affiliated with Cloudflare. MIT license.
