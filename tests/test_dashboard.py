import os
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from hivemind.config import Settings
from hivemind.server import create_app


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.endswith("_API_KEY"):
            monkeypatch.delenv(key)
    app = create_app(Settings(tmp_path / "brain", None, "127.0.0.1", 0, 10, 500))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(500):
                if server.started:
                    break
                time.sleep(.01)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(5)


def test_dark_dashboard(dashboard):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("BROWSER_CHANNEL"),
                                     executable_path=os.getenv("BROWSER_EXECUTABLE"))
        page = browser.new_page(color_scheme="dark")
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(dashboard)
        assert not errors, errors
        page.fill("#add-text", "long" * 50)
        page.click("#add-form button")
        page.wait_for_selector("#brain-list .item")
        page.click('[data-tab="war"]')
        page.select_option("#war-mode", "demo")
        page.fill("#war-question", "Which option?")
        page.click("#war-run")
        page.wait_for_selector(".verdict")
        page.click('[data-tab="tasks"]')
        page.fill("#task-title", "task" * 35)
        page.fill("#task-prompt", "Compare options")
        page.click("#task-form [type=submit]")
        page.wait_for_selector(".resolve-form")
        overflow = []
        for view in ("simple", "advanced"):
            page.click(f'button[data-view="{view}"]')
            for width in (320, 390, 900, 1440):
                page.set_viewport_size({"width": width, "height": 850})
                for tab in ("brain", "war", "tasks", "connect"):
                    page.click(f'[data-tab="{tab}"]')
                    if folder := os.getenv("DASHBOARD_SHOTS"):
                        page.screenshot(path=Path(folder) / f"{view}-{tab}-{width}.png", full_page=True)
                    assert page.locator(".switch button").last.bounding_box()["height"] < 40
                    actual = page.evaluate("document.documentElement.scrollWidth")
                    if actual > width:
                        overflow.append((tab, width, actual))
        assert not errors
        assert not overflow, overflow
        page.click('[data-tab="war"]')
        assert page.locator("#war-save").bounding_box()["width"] < 30
        page.click('[data-tab="brain"]')
        page.wait_for_selector("#brain-list .item:nth-child(2)", timeout=3000)
        assert page.is_visible("#history-btn")
        page.reload()
        page.wait_for_selector("#source-chips")
        page.click('[data-source="gemini"]')
        page.get_by_text("No matches.", exact=False).wait_for()
        page.fill("#add-category", "custom")
        page.click('button[data-view="simple"]')
        assert not page.is_visible("#history-btn")
        page.wait_for_selector("#brain-list .item")
        page.fill("#add-text", "Simple memory")
        page.click("#add-form button")
        entry = page.locator("#brain-list .item").filter(has_text="Simple memory")
        assert "notes" in entry.inner_text()
        page.click('[data-tab="war"]')
        assert not page.is_visible("#war-models")
        assert page.is_visible("#war-mode")
        page.route("**/api/**", lambda route: route.fulfill(status=401, json={}))
        page.reload()
        page.fill("#token-input", "discard")
        page.keyboard.press("Escape")
        page.wait_for_selector("#token-dialog", state="hidden")
        playwright.expect(page.locator("#token-input")).to_have_value("")
        assert not page.evaluate("localStorage.getItem('hivemind_token')")
        assert not errors
        browser.close()


def test_mcp_sdk(dashboard):
    import asyncio
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def exchange():
        async with streamable_http_client(dashboard + "/mcp") as (read, write, _):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                assert init.protocolVersion == "2025-11-25"
                assert len((await session.list_tools()).tools) == 13
                assert not (await session.call_tool("brain_add", {"text": "test"})).isError
                result = await session.call_tool("brain_read", {})
                assert result.structuredContent["count"] == 1

    asyncio.run(exchange())
