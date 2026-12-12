import asyncio
import copy
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import threading

import pytest
from playwright.async_api import async_playwright

from engine.jobs.browser import BrowserSession
from engine.jobs.config import DEFAULT_CONFIG, JobError


def test_cdp_attach_and_disconnect_leaves_browser_alive():
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *_args): pass
    root=Path(__file__).parents[1]/"engine"/"jobs"
    server=ThreadingHTTPServer(("127.0.0.1",0),partial(Quiet,directory=str(root)))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",0));cdp_port=probe.getsockname()[1]
    async def scenario():
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel="msedge",headless=True,args=[f"--remote-debugging-port={cdp_port}","--remote-debugging-address=127.0.0.1"])
            try:
                context=await browser.new_context()
                page=await context.new_page()
                url=f"http://127.0.0.1:{server.server_port}/demo.html"
                await page.goto(url)
                cfg=copy.deepcopy(DEFAULT_CONFIG);cfg.update(cdp_url=f"http://127.0.0.1:{cdp_port}",target_url=url)
                async with BrowserSession(cfg) as adapter:
                    assert await adapter.page.title()=="面试猴 · 本地岗位演示"
                assert browser.is_connected() and not page.is_closed()
                assert await page.get_by_role("heading",level=1).count()==1
            finally:
                await browser.close()
    try:
        asyncio.run(scenario())
    finally:
        server.shutdown();server.server_close()


def test_recipient_and_draft_changes_block_sending():
    async def scenario():
        cfg=copy.deepcopy(DEFAULT_CONFIG)
        async def checkpoint(_seconds=0): pass
        async with BrowserSession(cfg,True) as adapter:
            job=(await adapter.cards())[0]
            await adapter.open_chat(job,checkpoint)
            await adapter.fill("本地测试消息")
            await adapter.chat_page.locator(".chat-input").fill("手动修改后的草稿")
            with pytest.raises(JobError) as error:
                await adapter.send("本地测试消息",checkpoint)
            assert error.value.code=="DRAFT_CHANGED"
            await adapter.chat_page.locator(".chat-header").evaluate("el=>el.textContent='其他公司的其他岗位'")
            with pytest.raises(JobError) as error:
                await adapter.verify_recipient()
            assert error.value.code=="RECIPIENT_MISMATCH"
            assert await adapter.chat_page.locator(".message-item").count()==0
    asyncio.run(scenario())
