"""Run: python -m unittest test_pocketdir"""
import http.client
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import quote

import pocketdir

TOKEN = "secret-token"


class PocketDirTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        (base / "outside").mkdir()
        (base / "outside" / "private.txt").write_text("private")
        root = base / "root"
        (root / "sub dir").mkdir(parents=True)
        (root / "a.txt").write_bytes(b"0123456789")
        (root / "empty.txt").write_bytes(b"")
        (root / "app.ts").write_text("const x = 1")
        (root / "page.html").write_text("<p>hi")
        (root / "long.txt").write_text("한" * 9000, encoding="utf-8")
        (root / "sub dir" / "한글 #1&.md").write_text("안녕", encoding="utf-8")
        (root / ".env").write_text("KEY=1")
        link = root / "link"
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(base / "outside")],
                           check=True, capture_output=True)
        else:
            link.symlink_to(base / "outside")
        cls.link = link
        cls.server = pocketdir.make_server(root, TOKEN)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        os.rmdir(cls.link) if os.name == "nt" else cls.link.unlink()
        cls.tmp.cleanup()

    def get(self, path, token=TOKEN, method="GET", **headers):
        c = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        c.request(method, f"/{token}/{path}" if token else f"/{path}", headers=headers)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r, body

    def test_token_required(self):
        for token in (None, "wrong", "SECRET-TOKEN"):
            self.assertEqual(self.get("a.txt", token=token)[0].status, 404)

    def test_stays_inside_folder(self):
        for path in ("../outside/private.txt", "%2e%2e/outside/private.txt", "..%5coutside%5cprivate.txt",
                     "link/private.txt", "link/", "C:/Windows/win.ini", "a.txt::$DATA", "%00"):
            r, body = self.get(path)
            self.assertEqual(r.status, 404, path)
            self.assertNotIn(b"private", body)

    def test_hidden_and_links_not_listed_or_served(self):
        _, body = self.get("")
        self.assertIn(b"a.txt", body)
        self.assertNotIn(b".env", body)
        self.assertNotIn(b"link", body)
        self.assertEqual(self.get(".env")[0].status, 404)

    def test_unicode_names(self):
        name = quote("한글 #1&.md")
        _, body = self.get("sub%20dir/")
        self.assertIn(f'href="./{name}"'.encode(), body)
        r, body = self.get(f"sub%20dir/{name}")
        self.assertEqual((r.status, body.decode()), (200, "안녕"))

    def test_folder_redirect(self):
        r, _ = self.get("sub%20dir")
        self.assertEqual((r.status, r.getheader("Location")), (301, "sub%20dir/"))

    def test_types(self):
        for name in ("app.ts", "long.txt", "empty.txt"):
            r, _ = self.get(name)
            self.assertEqual(r.getheader("Content-Type"), "text/plain; charset=utf-8", name)
        r, _ = self.get("page.html")
        self.assertIn("sandbox", r.getheader("Content-Security-Policy"))

    def test_ranges(self):
        for header, want in (("bytes=2-4", b"234"), ("bytes=7-", b"789"), ("bytes=-2", b"89"), ("bytes=8-99", b"89")):
            r, body = self.get("a.txt", Range=header)
            self.assertEqual((r.status, body), (206, want), header)
        self.assertEqual(self.get("a.txt", Range="bytes=50-")[0].status, 416)

    def test_head_download_and_read_only(self):
        r, body = self.get("a.txt", method="HEAD")
        self.assertEqual((r.status, r.getheader("Content-Length"), body), (200, "10", b""))
        self.assertIn("attachment", self.get("a.txt?dl")[0].getheader("Content-Disposition"))
        for method in ("POST", "PUT", "DELETE"):
            self.assertEqual(self.get("a.txt", method=method)[0].status, 501)


if __name__ == "__main__":
    unittest.main()
