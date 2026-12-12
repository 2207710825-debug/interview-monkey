"""使用真实 Edge DOM 的本地联调；从不连接招聘网站或读取登录资料。"""
import asyncio
import copy
import json
import time

import pytest

from engine.jobs.browser import BrowserSession
from engine.jobs.config import DEFAULT_CONFIG, JobConfigStore, JobError, SCHEMA, render_greeting, validate_config
from engine.jobs.matching import numeric_range, skip_reason
from engine.jobs.service import JobService
from engine.jobs.worker import JobAutomationWorker
from jsonschema import Draft202012Validator


def config():
    value = copy.deepcopy(DEFAULT_CONFIG)
    value["variables"]["核心技术栈"] = "Python、OpenCV"
    return value


def wait_for(worker, predicate, timeout=18):
    end = time.monotonic()+timeout
    while time.monotonic() < end:
        state = worker.snapshot()
        if predicate(state):
            return state
        if state["state"] == "error":
            pytest.fail(json.dumps(state, ensure_ascii=False))
        time.sleep(.05)
    pytest.fail("等待超时："+json.dumps(worker.snapshot(), ensure_ascii=False))


def test_schema_and_atomic_persistence(tmp_path):
    Draft202012Validator.check_schema(SCHEMA)
    store = JobConfigStore(tmp_path)
    assert store.load() == DEFAULT_CONFIG
    value = config()
    value["industries"] = ["人工智能", "计算机软件"]
    assert store.save(value) == value
    assert JobConfigStore(tmp_path).load() == value
    assert not (tmp_path/"jobs-config.tmp").exists()


@pytest.mark.parametrize("change", [
    {"cdp_url": "http://0.0.0.0:9222"}, {"cdp_url": "http://127.0.0.1:99999"},
    {"target_url": "https://www.zhipin.com.evil.example/job"}, {"interval_seconds": 0},
    {"experience": {"min": 5, "max": 1}}, {"salary_k": {"min": -1, "max": 10}},
    {"send_mode": "unsafe"}, {"unknown_field": True},
])
def test_invalid_config_rejected(change):
    value = config(); value.update(change)
    with pytest.raises(JobError):
        validate_config(value, for_run=True)


@pytest.mark.parametrize("template", ["{missing}", "{x.__class__}", "{x[0]}", "{x!r}", "{x:1000}", "{"])
def test_template_no_expression_access(template):
    with pytest.raises(JobError):
        render_greeting(template, {"x": "test"})


def test_template_and_matching():
    assert render_greeting("我有{工作年限}，熟悉{核心技术栈}", {"工作年限":"3年", "核心技术栈":"C++"}) == "我有3年，熟悉C++"
    assert numeric_range("20-30K·14薪", "salary_k") == (20,30)
    assert numeric_range("10000人以上", "company_size") == (10000,float("inf"))
    c = config(); c.update(keywords=["视觉", "Java"],city="上海",salary_k={"min":20,"max":50})
    job = {"title":"视觉算法工程师", "url":"https://www.zhipin.com/job_detail/test.html", "city":"上海·徐汇区", "activity":"今日活跃", "salary_k":"25-35K·14薪"}
    assert not skip_reason(job,c)
    assert "未显示" in skip_reason({**job,"activity":""},c)
    assert "不活跃" in skip_reason({**job,"activity":"不在线"},c)
    assert skip_reason({**job,"salary_k":"面议"},c)


def test_real_dom_complete_pause_and_confirm(tmp_path):
    events=[]
    w=JobAutomationWorker(tmp_path,events.append)
    try:
        w.start(config(),demo=True)
        first=wait_for(w,lambda s:s["pending"] is not None)
        assert first["pending"]["stage"] == "open" and first["sent"] == 0
        w.control("pause")
        time.sleep(.15)
        assert w.snapshot()["scanned"] == first["scanned"]
        with pytest.raises(JobError):
            w.control("approve",first["pending"]["token"])
        w.control("resume")
        w.control("approve",first["pending"]["token"])
        draft=wait_for(w,lambda s:s["pending"] and s["pending"]["stage"]=="send")
        assert draft["drafted"] == 1 and draft["sent"] == 0
        with pytest.raises(JobError):
            w.control("approve",first["pending"]["token"])
        w.control("approve",draft["pending"]["token"])
        second=wait_for(w,lambda s:s["pending"] and s["pending"]["stage"]=="open" and s["scanned"]>1)
        assert second["sent"] == 1
        w.control("skip",second["pending"]["token"])
        end=wait_for(w,lambda s:s["state"]=="completed")
        assert (end["scanned"],end["skipped"],end["processed"],end["sent"]) == (4,3,1,1)
        records=[json.loads(x) for x in (tmp_path/"jobs-events.jsonl").read_text().splitlines()]
        assert records and all("pending" not in r and "message" not in r for r in records)
        assert not (tmp_path/"jobs-ledger.sqlite3").exists()  # 演示不污染正式去重记录
    finally:
        w.shutdown()


def test_stop_while_pending_and_no_double_start(tmp_path):
    w=JobAutomationWorker(tmp_path)
    try:
        w.start(config(),True)
        wait_for(w,lambda s:s["pending"] is not None)
        with pytest.raises(JobError,match="正在运行"):
            w.start(config(),True)
        w.control("stop")
        end=wait_for(w,lambda s:s["state"]=="stopped")
        assert end["sent"] == 0 and end["pending"] is None
    finally:
        w.shutdown()


def test_interval_countdown_can_be_stopped(tmp_path):
    c=config();c["send_mode"]="interval";c["interval_seconds"]=10
    w=JobAutomationWorker(tmp_path)
    try:
        w.start(c,True)
        wait_for(w,lambda s:s["state"]=="countdown")
        w.control("stop")
        assert wait_for(w,lambda s:s["state"]=="stopped")["sent"] == 0
    finally:
        w.shutdown()


def test_demo_does_not_overwrite_saved_config(tmp_path):
    svc=JobService(tmp_path);original=config();original["city"]="北京"
    svc.save(original)
    try:
        svc.start(config(),True)
        assert svc.load()["config"]["city"] == "北京"
    finally:
        svc.close()


def test_real_dom_filters_and_form_no_submit():
    async def scenario():
        c=config();c.update(city="上海",industries=["人工智能"],experience={"min":3,"max":5},salary_k={"min":20,"max":50},company_size={"min":100,"max":499})
        async def checkpoint(seconds=0):
            if seconds: await asyncio.sleep(seconds)
        async with BrowserSession(c,True) as adapter:
            await adapter.apply_filters("视觉",checkpoint,lambda _:None)
            assert await adapter.page.get_by_label("城市",exact=True).input_value()=="上海"
            assert await adapter.page.get_by_label("公司行业",exact=True).input_value()=="人工智能"
            jobs=await adapter.cards()
            assert len(jobs)==4
            assert not await adapter.next_page(checkpoint)
            adapter.config["form_fields"]={"姓名":"演示用户","求职意向":"算法工程师"}
            await adapter.fill_application(checkpoint)
            assert await adapter.page.get_by_label("姓名",exact=True).input_value()=="演示用户"
            with pytest.raises(JobError,match="已有内容"):
                await adapter.fill_application(checkpoint)
    asyncio.run(scenario())


def test_unknown_send_is_not_retried(tmp_path):
    class UnknownSend:
        opened=0
        def __init__(self,*_args):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*_args):pass
        async def apply_filters(self,*_args):pass
        async def cards(self):return [{"id":"job-1","url":"https://www.zhipin.com/job_detail/test.html","title":"算法工程师","company":"示例公司","activity":"今日活跃"}]
        async def next_page(self,*_args):return False
        async def open_chat(self,*_args):UnknownSend.opened+=1
        async def fill(self,*_args):pass
        async def send(self,*_args):raise JobError("SEND_UNCERTAIN","等待人工核对")
    worker=JobAutomationWorker(tmp_path,session_factory=UnknownSend)
    def approve(event):
        if event['pending']:worker.control('approve',event['pending']['token'])
    worker.callback=approve
    try:
        worker.start(config())
        end=time.monotonic()+5
        while worker.snapshot()['running'] and time.monotonic()<end:time.sleep(.02)
        assert worker.snapshot()['code']=='SEND_UNCERTAIN'
        assert worker.ledger('job-1')=='sending_check_browser'
        worker.start(config())
        result=wait_for(worker,lambda s:s['state']=='completed')
        assert result['skipped']==1 and UnknownSend.opened==1
    finally:worker.shutdown()
