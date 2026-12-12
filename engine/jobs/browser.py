"""Playwright DOM 适配层。仅使用公开页面控件，不调用招聘平台私有接口。"""
import re
from pathlib import Path
from urllib.parse import urlsplit, urljoin, urlunsplit

from .config import JobError


def canonical_url(url):
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def same_job_page(left, right):
    """BOSS 旧 /job 路由会跳转到 /jobs；没有指定 query 时复用唯一搜索页。"""
    a, b = urlsplit(left), urlsplit(right)
    path = lambda p: re.sub(r"/web/geek/job/?$", "/web/geek/jobs", p.rstrip("/"))
    return (a.scheme, a.netloc, path(a.path)) == (b.scheme, b.netloc, path(b.path)) and (not b.query or a.query == b.query)


class BrowserSession:
    """停止时仅断开用户浏览器；只有演示浏览器由本模块负责关闭。"""
    def __init__(self, config, demo=False):
        self.config, self.demo = config, demo
        self.pw = self.browser = None

    async def __aenter__(self):
        from playwright.async_api import async_playwright
        self.pw = await async_playwright().start()
        try:
            if self.demo:
                self.browser = await self.pw.chromium.launch(channel="msedge", headless=True)
                context = await self.browser.new_context()
                html = Path(__file__).with_name("demo.html").read_text(encoding="utf-8")
                await context.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html", body=html))
                page = await context.new_page()
                await page.goto("http://127.0.0.1/jobs-demo")
            else:
                self.browser = await self.pw.chromium.connect_over_cdp(self.config["cdp_url"], timeout=10000, no_defaults=True)
                if not self.browser.contexts:
                    raise JobError("NO_CONTEXT", "浏览器没有可用会话，请先打开网页并登录")
                context = self.browser.contexts[0]
                # 用户指定准确地址；不随机接管另一个标签页。
                matches = [p for p in context.pages if same_job_page(p.url, self.config["target_url"])]
                if len(matches) > 1:
                    raise JobError("AMBIGUOUS_TAB", "相同地址打开了多个标签页，请保留一个后重试")
                page = matches[0] if matches else await context.new_page()
                if not matches:
                    await page.goto(self.config["target_url"], wait_until="domcontentloaded", timeout=15000)
            page.set_default_timeout(7000)
            self.adapter = BossAdapter(page, self.config, self.demo)
            return self.adapter
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def __aexit__(self, *_args):
        try:
            if self.demo and self.browser:
                await self.browser.close()
        finally:
            if self.pw:
                # 不调用用户的 browser.close()/context.close()，不清除 Cookie。
                await self.pw.stop()


class BossAdapter:
    """BOSS DOM 选择器集中管理；关键控件不唯一或变动时失败关闭。"""
    CARD = ".job-card-wrapper"
    def __init__(self, page, config, demo=False):
        self.page, self.config, self.demo = page, config, demo
        self.chat_page = None
        self.current_job = None

    async def check_page(self, page=None):
        page = page or self.page
        if page.is_closed():
            raise JobError("PAGE_CLOSED", "招聘页面已关闭，请重新启动任务")
        allowed = urlsplit(self.config["target_url"]).hostname
        if not self.demo and urlsplit(page.url).hostname != allowed:
            raise JobError("NAVIGATION_CHANGED", "页面已跳转到其他站点，任务停止")
        for selector in (".geetest_panel:visible", ".verify-wrap:visible", ".captcha-container:visible", ".login-dialog:visible"):
            if await page.locator(selector).count():
                raise JobError("LOGIN_OR_VERIFICATION", "请在浏览器中完成登录或验证后重新启动；程序不会绕过验证")

    async def unique(self, locator, label):
        await locator.first.wait_for(state="visible")
        visible = locator.filter(visible=True)
        if await visible.count() != 1:
            raise JobError("AMBIGUOUS_ELEMENT", label + "不唯一，请检查当前页面")
        return visible

    async def explain_unready_page(self, code, message):
        """只在有界等待失败后诊断，正常的短暂加载不会提前中止任务。"""
        await self.check_page()
        loading = self.page.get_by_text(re.compile(r"^加载中[，,]?\s*请稍候[。.]*$|^加载中[.…]*$")).filter(visible=True)
        if await loading.count():
            raise JobError("PAGE_LOADING", "BOSS 页面仍在加载或反复刷新，尚未扫描岗位。请先让专用浏览器的职位列表稳定显示后重试")
        login = self.page.get_by_role("link", name="登录/注册", exact=True).filter(visible=True)
        if await login.count():
            raise JobError("LOGIN_REQUIRED", "专用浏览器当前显示“登录/注册”。请在该浏览器完成登录并确认职位列表可见后重试")
        raise JobError(code, message)

    async def select_option(self, label, value, checkpoint):
        """先等待异步弹层，再在所属控件中查找，不能点击后立即 count()。"""
        control = self.page.locator('.city-label').filter(visible=True) if label == "城市" else self.page.get_by_text(label, exact=True).filter(visible=True)
        try:
            await control.first.wait_for(state="visible", timeout=10000)
        except Exception:
            await self.explain_unready_page("FILTER_NOT_FOUND", f"等待“{label}”筛选器超时。请等待职位页加载完成；也可手动筛选后关闭自动点选")
        if await control.count() != 1:
            raise JobError("FILTER_NOT_FOUND", f"找不到唯一的“{label}”筛选器。可先在网页设置条件，再关闭“自动点选网页筛选器”")
        if label == "城市":
            current = control.locator('.cur-city-label')
            current_text = await current.inner_text() if await current.count() == 1 else await control.inner_text()
            if value == current_text.strip():
                return
        await checkpoint()
        try:
            await control.click(timeout=10000)
        except Exception:
            await self.explain_unready_page("FILTER_NOT_READY", f"无法打开“{label}”筛选器。请确认页面没有反复刷新或弹窗遮挡")
        option = self.page.get_by_text(value, exact=True).filter(visible=True)
        if label == "城市":
            # 城市名也会出现在岗位列表、当前城市标签中，不能在整个页面裸匹配。
            option = option.and_(self.page.locator('[class*="city"] :not(.cur-city-label)')).filter(has_not=self.page.locator('.cur-city-label'))
            option = option.and_(self.page.locator(':not(.city-label):not(.cur-city-label)'))
        else:
            option = option.and_(self.page.locator(':not(.placeholder-text)'))
        try:
            await option.first.wait_for(state="visible", timeout=10000)
        except Exception:
            await self.explain_unready_page("FILTER_NOT_READY", f"“{label}”弹层未出现“{value}”。若页面正在反复刷新，请先等待网页稳定；也可手动筛选后关闭自动点选")
        count = await option.count()
        if count != 1:
            raise JobError("FILTER_AMBIGUOUS", f"“{label}”弹层中有 {count} 个“{value}”，无法唯一定位，未继续点击")
        await checkpoint()
        await option.click()
        if label == "城市":
            # 选择后等待标签更新，防止还在刷新就继续操作后续控件。
            try:
                await self.page.locator('.city-label').filter(has_text=value).wait_for(state="visible", timeout=10000)
            except Exception as exc:
                raise JobError("FILTER_NOT_APPLIED", f"已点击“{value}”，但城市标签未更新，请在网页核对") from exc

    async def apply_filters(self, keyword, checkpoint, report):
        await self.check_page()
        if not self.config["apply_filters"]:
            report("沿用网页当前筛选；仍逐项核对岗位卡片")
            return
        if keyword:
            search = self.page.locator('input[placeholder*="职位"], input[placeholder*="搜索"]')
            field = await self.unique(search, "职位搜索框")
            await checkpoint()
            await field.fill(keyword)
            await checkpoint()
            await field.press("Enter")
        # 精确匹配已有区间才点选平台标签。自定义数值区间在卡片层核对，
        # 避免选一个窄区间把符合条件的岗位提前排除。
        native = [("城市", [self.config["city"]] if self.config["city"] else []),
                  ("公司行业", self.config["industries"])]
        for name, key, unit in (("工作经验", "experience", "年"), ("薪资待遇", "salary_k", "K"), ("公司规模", "company_size", "人")):
            bound = self.config[key]
            known = {"experience": [(1,3),(3,5),(5,10)], "salary_k": [(3,5),(5,10),(10,20),(20,50)], "company_size": [(20,99),(100,499),(500,999),(1000,9999)]}[key]
            pair = (bound["min"], bound["max"])
            if pair in known:
                native.append((name, [f"{pair[0]:g}-{pair[1]:g}{unit}"]))
            elif any(x is not None for x in pair):
                report(name + "采用卡片区间核对")
        for label, values in native:
            if not values:
                continue
            if len(values) > 1:
                report(label + "多选采用卡片任一匹配，保留网页宽范围")
                continue
            await checkpoint()
            # 演示页和具有无障碍标签的平台原生 select。
            select = self.page.get_by_label(label, exact=True)
            if await select.count() == 1 and await select.evaluate("el => el.tagName") == "SELECT":
                await select.select_option(label=values[0])
                continue
            await self.select_option(label, values[0], checkpoint)
        await self.check_page()

    async def cards(self):
        await self.check_page()
        try:
            await self.page.wait_for_selector(self.CARD, timeout=10000)
        except Exception:
            await self.check_page()
            empty = self.page.get_by_text(re.compile("暂无.*职位|没有找到.*职位|暂无相关岗位")).filter(visible=True)
            if await empty.count():
                return []
            await self.explain_unready_page("JOB_LIST_NOT_FOUND", "未找到岗位列表：请确认已登录、页面加载完成，或核对适配器选择器")
        jobs = []
        for card in await self.page.locator(self.CARD).filter(visible=True).all():
            async def text(selector):
                node = card.locator(selector).first
                return (await node.inner_text()).strip() if await node.count() else ""
            link = card.locator('a[href*="/job_detail/"]').first
            href = await link.get_attribute("href") if await link.count() else ""
            url = urljoin(self.page.url, href) if href else ""
            if url and not self.demo and urlsplit(url).hostname != "www.zhipin.com":
                continue
            job = {"url": url, "id": canonical_url(url),
                   "title": await text(".job-name"), "company": await text(".company-name"),
                   "city": await text(".job-area"), "salary_k": await text(".salary"),
                   "experience": await text(".job-info .tag-list, .job-card-footer .tag-list"),
                   "industry": await text(".company-tag-list"),
                   "company_size": await text(".company-tag-list"),
                   "activity": await text(".boss-online-tag, .boss-active-time")}
            jobs.append(job)
        return jobs

    async def next_page(self, checkpoint):
        await checkpoint()
        await self.check_page()
        next_link = self.page.locator('.options-pages a.next:not(.disabled), button[aria-label="下一页"]:not([disabled])').filter(visible=True)
        before = await self.page.locator(self.CARD).all_text_contents()
        if await next_link.count() != 1:
            # 无“下一页”的列表可能使用滚动加载；最多等待 2 秒，不无限滚动。
            cards = self.page.locator(self.CARD).filter(visible=True)
            if not await cards.count():
                return False
            await cards.last.evaluate("el => el.scrollIntoView({behavior:'smooth',block:'end'})")
            for _ in range(10):
                await checkpoint(.2)
                if await self.page.locator(self.CARD).all_text_contents() != before:
                    return True
            return False
        await next_link.scroll_into_view_if_needed()
        await checkpoint()
        await next_link.click()
        for _ in range(40):
            await checkpoint(.15)
            if await self.page.locator(self.CARD).all_text_contents() != before:
                return True
        raise JobError("PAGE_TIMEOUT", "翻页后岗位列表未更新，已停止以免重复处理")

    async def open_chat(self, job, checkpoint):
        self.current_job = job
        if self.demo:
            self.chat_page = self.page
            card = self.page.locator(self.CARD).filter(has_text=job["company"])
            await checkpoint()
            await card.get_by_role("button", name="沟通").click()
        else:
            if self.chat_page is None or self.chat_page.is_closed():
                self.chat_page = await self.page.context.new_page()
                self.chat_page.set_default_timeout(7000)
            await self.chat_page.goto(job["url"], wait_until="domcontentloaded", timeout=15000)
            await self.check_page(self.chat_page)
            title = self.chat_page.locator(".job-banner .name h1, .job-banner h1")
            if await title.count() != 1 or job["title"] not in await title.inner_text():
                raise JobError("RECIPIENT_MISMATCH", "岗位详情与待处理岗位不一致，未发起沟通")
            button = await self.unique(self.chat_page.get_by_role("link", name=re.compile("^(立即沟通|继续沟通)$")), "沟通按钮")
            await button.evaluate("el => el.scrollIntoView({behavior:'smooth',block:'center'})")
            await checkpoint(.3)
            await button.click()
        await self.chat_page.wait_for_selector('.chat-editor[contenteditable="true"], textarea.chat-input', timeout=10000)
        await self.verify_recipient()

    async def verify_recipient(self):
        await self.check_page(self.chat_page)
        heading = self.chat_page.locator(".chat-job-info, .chat-position, .chat-header")
        text = " ".join(await heading.all_text_contents())
        if not self.current_job or not all(x and x in text for x in (self.current_job["title"], self.current_job["company"])):
            raise JobError("RECIPIENT_MISMATCH", "无法同时核对当前沟通的岗位和公司，已停止，请在网页人工核对")

    async def fill(self, text):
        await self.verify_recipient()
        editor = await self.unique(self.chat_page.locator('.chat-editor[contenteditable="true"], textarea.chat-input'), "消息输入框")
        current = await editor.evaluate("el => el.value === undefined ? el.innerText : el.value")
        if current.strip():
            raise JobError("EXISTING_DRAFT", "聊天框已有草稿，未覆盖，请先在网页处理草稿")
        await editor.fill(text)

    async def send(self, text, checkpoint):
        await self.verify_recipient()
        editor = await self.unique(self.chat_page.locator('.chat-editor[contenteditable="true"], textarea.chat-input'), "消息输入框")
        current = await editor.evaluate("el => el.value === undefined ? el.innerText : el.value")
        if current != text:
            raise JobError("DRAFT_CHANGED", "网页草稿已变化，未发送；请核对后重新操作")
        outgoing = self.chat_page.locator(".message-item.is-self .text, .message-item.mine .text").filter(has_text=text)
        before = await outgoing.count()
        button = await self.unique(self.chat_page.get_by_role("button", name="发送", exact=True), "发送按钮")
        await checkpoint()
        await button.click()
        for _ in range(40):
            # 点击后的确认阶段不能被 pause 打断；未知结果不得自动重试。
            import asyncio
            await asyncio.sleep(.1)
            if await outgoing.count() > before:
                return
        raise JobError("SEND_UNCERTAIN", "已点击发送但未看到新增消息，结果待核对；不会自动重发")

    async def keep_draft(self):
        # 下个岗位使用新的详情页，避免导航掉用户选择保留的草稿。
        if not self.demo:
            self.chat_page = None

    async def fill_application(self, checkpoint):
        await self.check_page()
        # 只填有明确 label 的文本字段；不上传附件、不勾选协议、不提交表单。
        for label, value in self.config["form_fields"].items():
            field = await self.unique(self.page.get_by_label(label, exact=True), label)
            kind = await field.evaluate("el => ({tag:el.tagName,type:el.type,value:el.value,readonly:el.readOnly})")
            if kind["tag"] not in ("INPUT", "TEXTAREA") or kind["type"] in ("file", "password", "checkbox", "radio", "hidden", "submit") or kind["readonly"]:
                raise JobError("UNSUPPORTED_FIELD", "仅支持普通可编辑文本字段：" + label)
            if kind["value"]:
                raise JobError("EXISTING_DRAFT", label + "已有内容，未覆盖")
            await checkpoint()
            await field.fill(value)
