#!/usr/bin/env python3
"""Share a folder read-only through a temporary Cloudflare quick tunnel.

  pocketdir.py start DIR [--minutes 120] [--hidden]
  pocketdir.py status
  pocketdir.py stop

Standard library only. cloudflared is downloaded on first use if not installed.
"""
import argparse
import hashlib
import html
import io
import json
import mimetypes
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

HOME = Path.home() / ".cache" / "pocketdir"
RELEASE_API = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"
TUNNEL_URL = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
WINDOWS = os.name == "nt"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if WINDOWS else 0

# Set explicitly: the Windows registry can give wrong types for these.
INLINE_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
}

PAGE = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>{title}</title><style>
:root{{color-scheme:light dark}}
body{{font:16px system-ui,sans-serif;margin:0 auto;max-width:800px;padding:12px}}
h1{{font-size:18px;overflow-wrap:anywhere}}
li{{display:flex;gap:12px;align-items:center;border-top:1px solid #8884}}
ul{{list-style:none;padding:0}}
a{{text-decoration:none;padding:12px 0}}
.n{{flex:1;overflow-wrap:anywhere}}
small{{opacity:.65;white-space:nowrap}}
</style><h1>{title}</h1><ul>{rows}</ul>"""


# ---------- file server ----------

def resolve(root, rel, hidden):
    """Map a URL path to a real path inside root, or None if not allowed."""
    parts = [p for p in rel.split("/") if p]
    if any(p in (".", "..") or "\\" in p or ":" in p or "\0" in p for p in parts):
        return None
    try:
        # resolve() follows links and expands Windows short names, so the checks
        # below see the real location.
        path = root.joinpath(*parts).resolve(strict=True)
        inside = path.relative_to(root)
    except (OSError, ValueError, RuntimeError):
        return None
    if not hidden and any(p.startswith(".") for p in (*parts, *inside.parts)):
        return None
    return path


def content_type(path):
    known = INLINE_TYPES.get(path.suffix.lower())
    if known:
        return known
    with path.open("rb") as f:
        head = f.read(8192)
    if b"\0" in head:
        return mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    try:
        head[:-3].decode("utf-8") if len(head) == 8192 else head.decode("utf-8")
        return "text/plain; charset=utf-8"
    except UnicodeDecodeError as e:
        # A character cut at the end of the sample is still UTF-8.
        if len(head) == 8192 and e.start >= len(head) - 7:
            return "text/plain; charset=utf-8"
        return "text/plain"


def parse_range(header, size):
    """Return (start, end) inclusive, None to send everything, or False if invalid."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", header or "")
    if not m or m.groups() == ("", ""):
        return None
    first, last = m.groups()
    if first:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
    else:
        start, end = max(size - int(last), 0), size - 1
    return (start, end) if start <= end else False


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def make_server(root, token, hidden=False):
    root = Path(root).resolve(strict=True)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 60

        def log_message(self, *args):
            pass

        def end_headers(self):
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Robots-Tag", "noindex")
            super().end_headers()

        def do_GET(self):
            url = urlsplit(self.path)
            got, _, rel = url.path.lstrip("/").partition("/")
            if not secrets.compare_digest(got.encode(), token.encode()):
                return self.send_error(404)
            path = resolve(root, unquote(rel), hidden)
            if path is None:
                return self.send_error(404)
            try:
                if path.is_dir():
                    if not url.path.endswith("/"):
                        self.send_response(301)
                        self.send_header("Location", quote(url.path.rsplit("/", 1)[1], safe="%") + "/")
                        self.send_header("Content-Length", "0")
                        return self.end_headers()
                    return self.send_listing(path)
                if path.is_file():
                    return self.send_file(path, download=url.query == "dl")
            except (ConnectionError, TimeoutError):
                self.close_connection = True
                return
            except OSError:
                pass
            self.send_error(404)

        do_HEAD = do_GET

        def send_listing(self, folder):
            entries = []
            for child in folder.iterdir():
                rel = child.relative_to(root).as_posix()
                if resolve(root, rel, hidden) is None:
                    continue
                try:
                    entries.append((not child.is_dir(), child.name.lower(), child.name, child.stat()))
                except OSError:
                    continue
            rows = ['<li><a class=n href="../">&#8593; ..</a></li>'] if folder != root else []
            for is_file, _, name, st in sorted(entries, key=lambda e: e[:3]):
                href, label = "./" + quote(name), html.escape(name)
                if is_file:
                    when = time.strftime("%m-%d %H:%M", time.localtime(st.st_mtime))
                    rows.append(
                        f'<li><a class=n href="{href}">{label}</a><small>{human(st.st_size)} · {when}</small>'
                        f'<a href="{href}?dl" aria-label="Download {label}">&#8681;</a></li>')
                else:
                    rows.append(f'<li><a class=n href="{href}/">&#128193; {label}</a></li>')
            title = html.escape("/".join((root.name or str(root), *folder.relative_to(root).parts)))
            body = PAGE.format(title=title, rows="".join(rows)).encode("utf-8", "replace")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def send_file(self, path, download):
            ctype = content_type(path)
            with path.open("rb") as f:
                size = os.fstat(f.fileno()).st_size
                rng = parse_range(self.headers.get("Range"), size)
                if rng is False:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                start, end = rng or (0, size - 1)
                left = end - start + 1
                self.send_response(206 if rng else 200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(left))
                self.send_header("Accept-Ranges", "bytes")
                if rng:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                if download:
                    self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
                # A shared page gets its own origin, so it cannot read the other files.
                if ctype.startswith("text/html"):
                    self.send_header("Content-Security-Policy", "sandbox allow-scripts allow-popups")
                elif ctype.startswith("image/svg"):
                    self.send_header("Content-Security-Policy", "sandbox")
                self.end_headers()
                if self.command == "HEAD":
                    return
                f.seek(start)
                while left > 0:
                    chunk = f.read(min(left, 256 * 1024))
                    if not chunk:  # the file shrank while being sent
                        self.close_connection = True
                        return
                    self.wfile.write(chunk)
                    left -= len(chunk)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    return server


# ---------- cloudflared ----------

def asset_name():
    machine = platform.machine().lower()
    arm64 = machine in ("arm64", "aarch64")
    if WINDOWS:
        return "cloudflared-windows-amd64.exe"  # also runs on Windows on ARM
    if sys.platform == "darwin":
        return f"cloudflared-darwin-{'arm64' if arm64 else 'amd64'}.tgz"
    if arm64:
        return "cloudflared-linux-arm64"
    if machine in ("x86_64", "amd64"):
        return "cloudflared-linux-amd64"
    sys.exit(f"No automatic download for {sys.platform}/{machine}. Install cloudflared yourself.")


def get_cloudflared():
    found = shutil.which("cloudflared")
    if found:
        return found
    target = HOME / ("cloudflared.exe" if WINDOWS else "cloudflared")
    if target.exists():
        return str(target)
    name = asset_name()
    with urllib.request.urlopen(RELEASE_API, timeout=30) as r:
        release = json.load(r)
    asset = next((a for a in release["assets"] if a["name"] == name), None)
    digest = (asset or {}).get("digest") or ""
    if not digest.startswith("sha256:"):
        sys.exit(f"No published checksum for {name}; not downloading. Install cloudflared yourself.")
    print(f"Downloading {name} {release['tag_name']} ({human(asset['size'])}) "
          "from github.com/cloudflare/cloudflared", flush=True)
    with urllib.request.urlopen(asset["browser_download_url"], timeout=60) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != digest[7:]:
        sys.exit("Checksum mismatch; the download was discarded.")
    if name.endswith(".tgz"):
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            data = tar.extractfile("cloudflared").read()
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    tmp.chmod(0o755)
    tmp.replace(target)
    return str(target)


# ---------- background process ----------

def write_state(path, state):
    tmp = path.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(path)


def serve(state_path, binary):
    """Runs detached. Exits when the state file is deleted or the time is up."""
    state = json.loads(state_path.read_text(encoding="utf-8"))
    server = make_server(state["dir"], state["token"], state["hidden"])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    # An empty config keeps the user's own named-tunnel config out of this.
    config = HOME / "empty.yml"
    config.touch()
    # shortcut: if this process is force-killed, cloudflared keeps running and
    # must be ended by hand. Use a Windows job object if that ever matters.
    tunnel = subprocess.Popen(
        [binary, "tunnel", "--no-autoupdate", "--config", str(config), "--url", f"http://127.0.0.1:{port}"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    log, ready = [], threading.Event()

    def read_log():
        url = None
        for line in tunnel.stderr:
            if ready.is_set():
                continue  # keep draining so cloudflared never blocks
            log.append(line.strip())
            m = TUNNEL_URL.search(line)
            url = url or (m and m.group())
            if url and "Registered tunnel connection" in line:
                state.update(url=f"{url}/{state['token']}/", port=port)
                ready.set()

    threading.Thread(target=read_log, daemon=True).start()
    published, give_up = False, time.time() + 60
    try:
        while state_path.exists() and time.time() < state["expires"]:
            if ready.is_set() and not published:
                write_state(state_path, state)
                published = True
            if tunnel.poll() is not None or (not published and time.time() > give_up):
                if not published:
                    write_state(state_path, {"error": "\n".join(log[-8:]) or "cloudflared gave no output"})
                    time.sleep(5)  # let `start` read it
                break
            time.sleep(0.5)
    finally:
        tunnel.terminate()
        state_path.unlink(missing_ok=True)


def alive(state):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{state['port']}/{state['token']}/", timeout=5):
            return True
    except (OSError, KeyError):
        return False


def describe(state):
    left = max(0, round((state["expires"] - time.time()) / 60))
    print(f"URL: {state['url']}\nFolder: {state['dir']}\nStops in: {left} min")


def cmd_start(args):
    folder = Path(args.dir).expanduser().resolve()
    if not folder.is_dir():
        sys.exit(f"Not a folder: {folder}")
    HOME.mkdir(parents=True, exist_ok=True)
    binary = get_cloudflared()
    state_path = HOME / f"share-{secrets.token_hex(4)}.json"
    write_state(state_path, {
        "dir": str(folder), "token": secrets.token_urlsafe(24), "hidden": args.hidden,
        "expires": time.time() + args.minutes * 60})
    cmd = [sys.executable, os.path.abspath(__file__), "_serve", str(state_path), binary]
    opts = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=HOME)
    if WINDOWS:
        flags = NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            proc = subprocess.Popen(cmd, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **opts)
        except OSError:  # the job we run in does not allow breakaway
            proc = subprocess.Popen(cmd, creationflags=flags, **opts)
    else:
        proc = subprocess.Popen(cmd, start_new_session=True, **opts)
    deadline = time.time() + 70
    while time.time() < deadline:
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            break
        except (OSError, ValueError):
            state = {}
        if "error" in state:
            state_path.unlink(missing_ok=True)
            sys.exit(f"The tunnel did not start:\n{state['error']}")
        if "url" in state:
            return describe(state)
        if proc.poll() is not None:
            break
        time.sleep(0.3)
    state_path.unlink(missing_ok=True)
    sys.exit("The file server did not start.")


def cmd_status(_):
    found = False
    for path in HOME.glob("share-*.json"):
        state = json.loads(path.read_text(encoding="utf-8"))
        if "url" not in state and time.time() - path.stat().st_mtime < 90:
            continue  # still starting
        if alive(state):
            describe(state)
            found = True
        else:
            path.unlink(missing_ok=True)  # left over from a reboot or crash
    if not found:
        print("Nothing is being shared.")


def cmd_stop(_):
    ports = []
    for path in HOME.glob("share-*.json"):
        state = json.loads(path.read_text(encoding="utf-8"))
        if alive(state):
            ports.append(state)
        path.unlink(missing_ok=True)
    deadline = time.time() + 10
    while any(alive(s) for s in ports):
        if time.time() > deadline:
            sys.exit("A file server is still running.")
        time.sleep(0.3)
    print(f"Stopped {len(ports)} file server(s).")


def minutes(text):
    n = int(text)
    if not 1 <= n <= 1440:
        raise argparse.ArgumentTypeError("must be between 1 and 1440")
    return n


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if sys.argv[1:2] == ["_serve"]:
        return serve(Path(sys.argv[2]), sys.argv[3])
    parser = argparse.ArgumentParser(description="Share a folder through a temporary Cloudflare tunnel.")
    sub = parser.add_subparsers(required=True)
    p = sub.add_parser("start")
    p.add_argument("dir")
    p.add_argument("--minutes", type=minutes, default=120)
    p.add_argument("--hidden", action="store_true", help="also share names starting with a dot")
    p.set_defaults(run=cmd_start)
    sub.add_parser("status").set_defaults(run=cmd_status)
    sub.add_parser("stop").set_defaults(run=cmd_stop)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
