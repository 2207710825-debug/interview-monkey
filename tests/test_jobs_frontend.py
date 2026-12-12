"""完整渲染页 + 真实 Python 桥接 + 本地演示浏览器；不触碰用户配置。"""
import asyncio
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

from playwright.async_api import async_playwright, expect
from engine.jobs.config import JobError
from engine.jobs.service import JobService

ROOT=Path(__file__).resolve().parents[1]


def test_jobs_page_end_to_end(tmp_path):
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self,*_args): pass
    server=ThreadingHTTPServer(("127.0.0.1",0),partial(Quiet,directory=str(ROOT/"renderer")))
    threading.Thread(target=server.serve_forever,daemon=True).start()

    async def scenario():
        loop=asyncio.get_running_loop();events=asyncio.Queue()
        service=JobService(tmp_path,lambda event:loop.call_soon_threadsafe(events.put_nowait,event))
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel="msedge",headless=True)
            page=await browser.new_page(viewport={"width":1160,"height":780})
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            async def bridge(name,args):
                try:
                    methods={"jobs_load":service.load,"jobs_save":service.save,"jobs_control":service.control}
                    if name=="jobs_start":
                        assert args[1] is True  # 此测试不能启动真实站点任务
                        return service.start(*args)
                    if name in methods: return methods[name](*args)
                    return {"ok":False,"error":"UI 联调只启用岗位模块"}
                except JobError as exc:
                    return {"ok":False,"error":str(exc),"code":exc.code}
            await page.expose_function("testBridge",bridge)
            await page.add_init_script("window.pywebview={api:new Proxy({}, {get:(_,name)=>(...args)=>window.testBridge(name,args)})}")
            async def pump():
                while True:
                    event=await events.get()
                    await page.evaluate("event=>window.jobAutomationEvent(event)",event)
            pump_task=asyncio.create_task(pump())
            try:
                await page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                await page.locator('[data-nav="jobs"]').click()
                await expect(page.locator('#jobsGreeting')).to_have_value(service.store.load()['greeting'])
                await page.locator('#jobsSkills').fill('Python、PyTorch、OpenCV')
                await page.locator('#jobsYears').fill('3年')
                await page.locator('#jobsKeywords').fill('视觉算法，Java')
                await page.locator('#jobsIndustryTags [data-tag="人工智能"]').click()
                await page.locator('#jobsSave').click()
                await expect(page.locator('#jobsNote')).to_have_text('配置已保存到本机')
                assert service.store.load()['keywords']==['视觉算法','Java']
                await page.locator('.jobs-head').scroll_into_view_if_needed()
                await page.screenshot(path=str(ROOT/'logs/jobs-20261212-ui.png'),full_page=True)
                # HTML 输入、按钮和导航均处于实际可见视区，没有横向挤出。
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                await page.locator('#jobsDemo').click()
                await expect(page.locator('#jobsApprove')).to_have_text('确认打开沟通',timeout=18000)
                await page.locator('#jobsPause').click()
                await expect(page.locator('#jobsPause')).to_have_text('继续')
                await expect(page.locator('#jobsApprove')).to_be_disabled()
                await page.locator('#jobsPause').click()
                await page.locator('#jobsApprove').click()
                await expect(page.locator('#jobsApprove')).to_have_text('确认发送话术',timeout=10000)
                await page.screenshot(path=str(ROOT/'logs/jobs-20261212-draft.png'),full_page=True)
                await page.locator('#jobsApprove').click()
                await expect(page.locator('#jobsCounts')).to_contain_text('已发送 1',timeout=10000)
                await page.locator('#jobsStop').click()
                await expect(page.locator('#jobsState')).to_contain_text('已停止',timeout=18000)
                assert service.store.load()['keywords']==['视觉算法','Java']
                await page.reload()
                await page.locator('[data-nav="jobs"]').click()
                await expect(page.locator('#jobsKeywords')).to_have_value('视觉算法，Java')
                await page.set_viewport_size({"width":920,"height":600})
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not errors,errors
            finally:
                await asyncio.to_thread(service.close)
                pump_task.cancel()
                try:await pump_task
                except asyncio.CancelledError:pass
                await browser.close()
    try:asyncio.run(scenario())
    finally:server.shutdown();server.server_close()
