import asyncio
import copy
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import threading

import pytest
from playwright.async_api import async_playwright

from engine.jobs.browser import BrowserSession, BossAdapter, same_job_page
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


def test_legacy_job_route_reuses_redirected_tab():
    assert same_job_page('https://www.zhipin.com/web/geek/jobs?query=Java','https://www.zhipin.com/web/geek/job')
    assert not same_job_page('https://www.zhipin.com/overseas/','https://www.zhipin.com/web/geek/job')
    assert not same_job_page('https://www.zhipin.com/web/geek/jobs?query=Java','https://www.zhipin.com/web/geek/jobs?query=Python')


def test_delayed_city_popup_ignores_city_text_in_job_card():
    async def scenario():
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel='msedge',headless=True)
            try:
                page=await browser.new_page()
                await page.set_content('''<div class="city-label"><span class="cur-city-label">城市</span></div>
                  <article class="job-card-wrapper"><span>成都</span></article>
                  <script>document.querySelector('.city-label').onclick=()=>setTimeout(()=>{
                  const panel=document.createElement('div');panel.className='city-dialog';
                  panel.innerHTML='<button>成都</button>';
                  panel.querySelector('button').onclick=()=>{document.querySelector('.cur-city-label').textContent='成都';panel.remove()};
                  document.body.append(panel)},350)</script>''')
                adapter=BossAdapter(page,copy.deepcopy(DEFAULT_CONFIG),True)
                async def checkpoint(_seconds=0):pass
                await adapter.select_option('城市','成都',checkpoint)
                assert await page.locator('.cur-city-label').inner_text()=='成都'
                assert await page.locator('.city-dialog').count()==0
                # 已经选中的城市直接复用，不重复打开弹层。
                await adapter.select_option('城市','成都',checkpoint)
                assert await page.locator('.city-dialog').count()==0
            finally:await browser.close()
    asyncio.run(scenario())


def test_unready_page_distinguishes_loading_login_and_missing_control():
    async def scenario():
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel='msedge',headless=True)
            try:
                page=await browser.new_page()
                adapter=BossAdapter(page,copy.deepcopy(DEFAULT_CONFIG),True)
                for html, expected in [
                    ('<p>加载中，请稍候</p>', 'PAGE_LOADING'),
                    ('<a href="/login">登录/注册</a>', 'LOGIN_REQUIRED'),
                    ('<div>职位列表</div>', 'FILTER_NOT_READY'),
                ]:
                    await page.set_content(html)
                    with pytest.raises(JobError) as error:
                        await adapter.explain_unready_page('FILTER_NOT_READY','筛选器尚未就绪')
                    assert error.value.code==expected
            finally:await browser.close()
    asyncio.run(scenario())


def test_delayed_city_control_and_ambiguous_options_do_not_misclick():
    async def scenario():
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel='msedge',headless=True)
            try:
                page=await browser.new_page()
                await page.set_content('''<script>setTimeout(()=>{
                    document.body.innerHTML='<div class="city-label">北京</div><div class="city-dialog" style="display:none"><button>成都</button><button>成都</button></div>';
                    document.querySelector('.city-label').onclick=()=>document.querySelector('.city-dialog').style.display='block';
                    document.querySelectorAll('button').forEach(b=>b.onclick=()=>document.title='wrong-click');
                },350)</script>''')
                adapter=BossAdapter(page,copy.deepcopy(DEFAULT_CONFIG),True)
                async def checkpoint(_seconds=0):pass
                with pytest.raises(JobError) as error:
                    await adapter.select_option('城市','成都',checkpoint)
                assert error.value.code=='FILTER_AMBIGUOUS'
                assert await page.title()!='wrong-click'
            finally:await browser.close()
    asyncio.run(scenario())
