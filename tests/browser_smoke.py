"""Optional browser smoke test for an installed wheel, using local Chrome or Chromium."""

import shutil
import socket
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright

from aegis.access import initialize
from aegis.demo import Sandbox
from aegis.web import create_app


def check(root):
    keys = initialize(root, ["alpha", "beta"])
    demo = Sandbox(root / "alpha.sqlite3")
    original = demo.start("receipt")
    recovered = demo.replay(original["id"], 3, 30)
    demo.replay(original["id"], 2, 7)
    demo.replay(recovered["id"], 2, 14)
    app = create_app(workspaces=root, seed=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            with sync_playwright() as p:
                chrome = shutil.which("chromium") or shutil.which("google-chrome")
                browser = p.chromium.launch(executable_path=chrome)
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.set_default_timeout(10000)
                page.goto(f"http://127.0.0.1:{sock.getsockname()[1]}/")

                def unlock(key):
                    page.fill("#access-key", key)
                    page.click("#unlock button")

                unlock("wrong")
                page.wait_for_selector("#login-error:text('recognized')")
                unlock(keys["alpha"]["viewer"])
                page.wait_for_selector("#branches")
                assert not page.is_visible("#new") and not page.is_visible("#resume")
                page.click("#branches")
                page.wait_for_selector("#view-node")
                assert page.locator(".branch-node").count() == 4
                page.click("#parent-node")
                page.click("#diff-node")
                page.wait_for_selector(".diffrow")
                page.click("#close-diff")
                with page.expect_download() as download:
                    page.click("[download]")
                assert download.value.suggested_filename.endswith(".py")
                page.set_viewport_size({"width": 375, "height": 810})
                page.click("#branches")
                page.wait_for_selector("#view-node")
                assert page.evaluate("document.body.scrollWidth") == 375
                page.click("#tree-close")
                assert page.evaluate("localStorage.length + sessionStorage.length") == 0
                page.click("#lock")
                unlock(keys["beta"]["editor"])
                page.wait_for_selector("#resume")
                assert page.locator(".run").count() == 1
                page.click("#resume")
                page.wait_for_selector("#main .tag.ok")
                assert page.locator(".run").count() == 2
                # A different recorder writes to the active workspace.
                Sandbox(root / "beta.sqlite3").start("receipt")
                page.wait_for_selector("#main .tag.blocked")
                assert page.locator(".run").count() == 3
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp) / "workspaces")
    print("Browser smoke test passed")
