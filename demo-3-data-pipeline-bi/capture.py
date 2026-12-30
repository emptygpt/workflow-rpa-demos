"""Replay the dashboard on loopback in an isolated Chrome profile and render the GIF."""

import base64
import json
import os
import select
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Thread

from app import ROOT, make_server


class Chrome:
    """Chrome DevTools Protocol over local file descriptors 3 and 4."""

    def __init__(self, process):
        self.process = process
        self.pending = bytearray()
        self.seq = 0
        self.session = None
        targets = self.call("Target.getTargets")["targetInfos"]
        page = next(item for item in targets if item["type"] == "page")
        result = self.call("Target.attachToTarget", targetId=page["targetId"], flatten=True)
        self.session = result["sessionId"]

    def call(self, method, **params):
        self.seq += 1
        message = {"id": self.seq, "method": method, "params": params}
        if self.session:
            message["sessionId"] = self.session
        self.process.stdin.write(json.dumps(message).encode() + b"\0")
        self.process.stdin.flush()
        deadline = time.monotonic() + 15
        while True:
            while b"\0" not in self.pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([self.process.stdout], [], [], remaining)[0]:
                    raise TimeoutError(method)
                block = os.read(self.process.stdout.fileno(), 65536)
                if not block:
                    raise RuntimeError("Chrome closed its pipe")
                self.pending.extend(block)
            raw, _, self.pending = self.pending.partition(b"\0")
            reply = json.loads(raw)
            if reply.get("id") == self.seq:
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

    def evaluate(self, expression):
        reply = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in reply:
            raise RuntimeError(reply["exceptionDetails"]["text"])
        return reply["result"].get("value")

    def wait(self, condition):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.evaluate(f"Boolean({condition})"):
                self.evaluate("document.fonts.ready.then(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)))))")
                return
            time.sleep(0.05)
        raise TimeoutError(condition)

    def viewport(self, width, height):
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                  deviceScaleFactor=1, mobile=width < 600)
        self.wait(f"window.innerWidth === {width}")

    def click(self, selector):
        rect = self.evaluate(f"document.querySelector({json.dumps(selector)}).getBoundingClientRect().toJSON()")
        for event in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=event, button="left", clickCount=1,
                      x=rect["x"] + rect["width"] / 2, y=rect["y"] + rect["height"] / 2)
        self.call("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)

    def capture(self, path, full=False):
        size = self.evaluate("({width: innerWidth, height: document.documentElement.scrollHeight})")
        if not self.evaluate("document.documentElement.scrollWidth <= innerWidth && document.querySelector('#error').hidden"):
            raise RuntimeError("Layout or request failure")
        options = {}
        if full:
            options = {"captureBeyondViewport": True, "clip": {**size, "x": 0, "y": 0, "scale": 1}}
        result = self.call("Page.captureScreenshot", format="png", **options)
        path.write_bytes(base64.b64decode(result["data"]))


def replay(browser, url, stage):
    browser.viewport(1360, 1240)
    browser.call("Page.navigate", url=url)
    browser.wait("document.querySelector('#total')?.textContent === '共 56 条' && document.querySelector('#energy svg')")
    browser.capture(stage / "step1.png")
    browser.click('[data-status="alert"]')
    browser.wait("document.querySelectorAll('#rows .alert').length === 8")
    browser.capture(stage / "step2.png")
    browser.click("#sample")
    browser.wait("""!document.querySelector('#report').hidden &&
        document.querySelector('#total').textContent === '共 11 条' &&
        document.querySelectorAll('#issues p').length === 2 &&
        document.querySelector('#distribution text').textContent === '64'""")
    browser.capture(stage / "step3.png")
    for width in (320, 390, 768, 1080):
        browser.viewport(width, 844)
        browser.capture(stage / "layout.png", full=True)
        if width == 390:
            (stage / "layout.png").rename(stage / "demo-mobile.png")
    print("Chrome: 56 rows -> 8 alerts -> 64 rows / 11 alerts / 2 errors. Layout checks passed.")


def run_chrome(binary, url, stage):
    with tempfile.TemporaryDirectory() as profile:
        command = [
            "sh", "-c", 'exec "$@" 3<&0 4>&1 </dev/null >/dev/null', "sh", binary,
            "--headless=new", "--remote-debugging-pipe", "--user-data-dir=" + profile,
            "--disable-background-networking", "--disable-sync", "--no-first-run",
            "--no-default-browser-check", "--disable-component-update", "--no-proxy-server",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "about:blank",
        ]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as process:
            try:
                browser = Chrome(process)
                replay(browser, url, stage)
                browser.call("Browser.close")
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


def main():
    binary = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not binary or not shutil.which("ffmpeg"):
        raise SystemExit("Install Chrome or Chromium and FFmpeg to rebuild screenshots.")
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        stage = Path(folder)
        with make_server(stage) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                run_chrome(binary, f"http://127.0.0.1:{server.server_port}/", stage)
            finally:
                server.shutdown()
                thread.join()
        subprocess.run([
            "ffmpeg", "-loglevel", "error", "-framerate", "1/2", "-i", "step%d.png",
            "-filter_complex", "split[a][b];[a]palettegen[p];[b][p]paletteuse=dither=none",
            "-loop", "0", "-final_delay", "400", "demo.gif",
        ], cwd=stage, check=True, timeout=45)
        (stage / "step1.png").rename(stage / "demo-dashboard.png")
        for directory, files in {
            "out": ["readings.sqlite3", "summary.json", "rejected.csv"],
            "assets": ["demo-dashboard.png", "demo-mobile.png", "demo.gif"],
        }.items():
            (ROOT / directory).mkdir(exist_ok=True)
            for name in files:
                (stage / name).replace(ROOT / directory / name)
        print("Updated out/ and assets/")


if __name__ == "__main__":
    main()
