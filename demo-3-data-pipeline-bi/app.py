"""Local-only HTTP dashboard. Run with python3 -B app.py."""

import errno
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from src.collector import DATA
from src.pipeline import Pipeline

ROOT = Path(__file__).resolve().parent
MAX_BYTES = 1024 * 1024
FILES = {
    "/": (ROOT / "web/index.html", "text/html"),
    "/dashboard.js": (ROOT / "web/dashboard.js", "text/javascript"),
    "/style.css": (ROOT / "web/style.css", "text/css"),
    "/sample.csv": (DATA / "batch_upload.csv", "text/csv"),
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Keep input and query text out of server logs.
        pass

    def send(self, body, mime, code=200, download=False):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        if download:
            self.send_header("Content-Disposition", 'attachment; filename="readings.csv"')
        self.end_headers()
        self.wfile.write(body)

    def json(self, payload, code=200):
        self.send(json.dumps(payload, ensure_ascii=False).encode(), "application/json", code)

    def do_GET(self):
        try:
            url = urlsplit(self.path)
            store = self.server.store
            if url.path in FILES:
                path, mime = FILES[url.path]
                self.send(path.read_bytes(), mime)
            elif url.path == "/health":
                with store.connection() as db:
                    db.execute("SELECT 1 FROM readings")
                self.json({"ok": True})
            elif url.path == "/api/summary":
                self.json(store.summary())
            elif url.path in ("/api/records", "/api/export.csv"):
                params = parse_qs(url.query, keep_blank_values=True, errors="strict", max_num_fields=8)
                status = params.get("status", [""])[0].strip()
                q = params.get("q", [""])[0].strip()
                if url.path == "/api/export.csv":
                    self.send(store.records(status, q, export=True), "text/csv", download=True)
                    return
                try:
                    page = int(params.get("page", ["1"])[0] or 1)
                    size = int(params.get("page_size", ["8"])[0] or 8)
                except ValueError:
                    raise ValueError("分页参数需为整数") from None
                self.json(store.records(status, q, page, size))
            else:
                self.json({"error": "路径不存在"}, 404)
        except UnicodeError:
            self.json({"error": "查询需使用 UTF-8"}, 400)
        except ValueError as error:
            self.json({"error": str(error)}, 400)
        except (sqlite3.Error, OSError):
            self.json({"error": "读取失败，请检查本地数据文件"}, 500)

    def do_POST(self):
        if self.path != "/api/import":
            return self.json({"error": "路径不存在"}, 404)
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            return self.json({"error": "请在本地看板导入"}, 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > MAX_BYTES:
                return self.json({"error": "文件超过 1 MiB"}, 413)
            if length <= 0:
                raise ValueError("需要 CSV 内容")
            mime = self.headers.get_content_type()
            if mime not in ("text/csv", "text/plain", "application/json"):
                return self.json({"error": "请提交 CSV 文本"}, 415)
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("上传内容不完整")
            text = raw.decode("utf-8-sig")
            if mime == "application/json":
                body = json.loads(text)
                if not isinstance(body, dict) or not isinstance(body.get("csv"), str):
                    raise ValueError("需要 csv 字符串")
                text = body["csv"]
            self.json(self.server.store.import_csv(text))
        except UnicodeError:
            self.json({"error": "请保存为 UTF-8 CSV"}, 400)
        except (json.JSONDecodeError, RecursionError):
            self.json({"error": "JSON 格式错误"}, 400)
        except ValueError as error:
            self.json({"error": str(error)}, 400)
        except (sqlite3.Error, OSError):
            self.json({"error": "请检查本地存储，核对已入库记录后重试"}, 500)


def make_server(folder, port=0, fetcher=None):
    store = Pipeline(folder, fetcher)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as error:
        if error.errno != errno.EADDRINUSE or not port:
            raise
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.store = store
    return server


if __name__ == "__main__":
    with make_server(ROOT / "out/local", 8765) as server:
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
