# 岗位筛选与沟通辅助

本模块集成在面试猴左侧 **智能助手 → 岗位筛选**。界面沿用现有深色玻璃主题。
复用 pywebview 的受控 Python 桥接，不新增公网服务、不修改 ASR/RAG 接口。

## 使用

1. 填写关键词、行业、城市及经验/月薪/人数区间。空白代表不限；区间有交集即符合。
2. 填写真实的工作年限和技术栈，编辑话术模板。没有填写的必要变量会阻止启动。
3. 点“保存配置”。首次可点“本地演示”，只操作本地虚构的 4 个岗位，不登录、不对外发消息，也不覆盖正式配置。
4. 展开“浏览器连接与网申地址”，点“打开专用浏览器”，在打开的 Edge 中手动登录 BOSS。
5. 核对目标页面完整 URL 和 CDP 地址后启动。默认先确认打开某个岗位的沟通，再确认发送文本。
6. 暂停冻结后续动作和等待时间；继续后恢复。停止不会撤回已经点击的网页动作；已经发出的消息需要在网站核对。

**BOSS 的“立即沟通”本身可能发送平台默认招呼。** 因此打开沟通前也需要确认。
“按间隔自动沟通与发送”只有在界面明确选择并确认后启用；每次打开沟通和自定义消息发送前分别等待所设秒数。
本模块不自动上传简历、点击交换联系方式或确认协议。

## 浏览器连接

只接收 `http://127.0.0.1:端口` 或 `http://localhost:端口` 的 CDP 地址。
“已有登录态”必须位于**已开启远程调试的 Chromium 浏览器**中；普通浏览器未开启 CDP 时无法直接连接。
专用目录与日常浏览器隔离，需要首次登录，之后保留该目录可复用登录态。
不会复制 Cookie、导出令牌或规避验证码；CDP 也不能保证平台不触发验证。

手动启动（PowerShell）：

```powershell
& 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe' `
  --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222 `
  "--user-data-dir=$env:APPDATA\InterviewMonkey\JobBrowser" `
  'https://www.zhipin.com/web/geek/job'
```

不要给调试端口配置公网转发。更改端口后需先正常退出该专用浏览器，再重新打开。
结束任务只断开 Playwright，保留用户浏览器及登录态。演示浏览器由模块创建并自动关闭。

## 文件与接入

| 文件 | 作用 |
|---|---|
| `config.schema.json` | Draft 2020-12 JSON Schema，配置版本 1 |
| `example.config.json` | 可审阅的完整配置示例；个人变量请按实际修改 |
| `config.py` | Schema/区间/URL 校验、变量白名单展开、原子保存 |
| `matching.py` | 卡片字段二次核对；缺少必要数据时跳过 |
| `browser.py` | Playwright CDP 生命周期、BOSS DOM 控件及网申文本字段 |
| `worker.py` | 单任务后台线程、asyncio 状态机、计数与回调、确认令牌、去重账本 |
| `service.py` | 配置与任务互斥、受控 Edge 启动入口 |
| `demo.html` | 虚构岗位与聊天 DOM，仅本地演示/测试 |
| `../../renderer/jobs.js`、`jobs.css` | 桌面页面与 Python 桥接消费 |

配置保存在 `%APPDATA%\InterviewMonkey\jobs-config.json`，任务状态日志为 `jobs-events.jsonl`，联系去重账本为 `jobs-ledger.sqlite3`。
配置可能包含自定义个人话术；只存本机，不提交 Git。日志只记状态、计数和错误码，不写话术、Cookie 或页面正文。
“已处理”指完成草稿保留或已确认发出；与“已发送”分开计数。

Python 入口：

```python
from engine.jobs.worker import JobAutomationWorker
worker = JobAutomationWorker(local_data_directory, callback=on_status)
worker.start(config, demo=False)
worker.control("pause")
worker.control("resume")
# pending 事件包含唯一 token、stage、岗位和待发文本；确认必须携带当前 token。
worker.control("approve", current_pending_token)  # 或 skip
worker.control("stop")
worker.shutdown()
```

桌面 API：`jobs_load / jobs_save / jobs_start / jobs_control / jobs_open_browser`。
返回 `{ok, config?, status?, error?, code?}`；回调为 `window.jobAutomationEvent(status)`。
状态包含 `run_id/state/paused/scanned/skipped/processed/drafted/sent/pending/message/code/demo`。
没有新增对外 HTTP/WebSocket 监听；如将来换 Electron，可复用同一回调结构通过 IPC 转发。

```mermaid
stateDiagram-v2
    idle --> connecting: 启动
    connecting --> filtering: CDP连接成功
    filtering --> running: 控件与列表就绪
    running --> awaiting_confirmation: 找到合适岗位
    awaiting_confirmation --> running: 确认或跳过
    running --> countdown: 间隔模式
    countdown --> running: 等待完成
    running --> completed: 达到上限或无更多岗位
    running --> stopped: 停止
    running --> error: 页面变化或结果不确定
```

暂停是正交标志：在检查点等待，不丢弃当前岗位；正在执行的一次 DOM 等待可能最多 15 秒后退出。
若点击发送后未见新增消息，返回 `SEND_UNCERTAIN`，保存“待核对”账本，后续运行跳过同一岗位，不自动重试。

## 平台适配范围与实测边界

- 仅使用公开 DOM，不调用/逆向 BOSS 私有 API，不提取客户端包，也未参考第三方自动投递项目的私有协议。
- BOSS 卡片、筛选菜单与聊天选择器集中在 `browser.py`。2026-12-12 实站检查观察到旧 `/web/geek/job` 跳转 `/web/geek/jobs`，城市入口为 `.city-label/.cur-city-label`；已兼容路由复用。**当前专用浏览器职位页反复进入加载状态，登录后的 BOSS 全流程仍未实测；不能把本地演示通过当作实站已通过。**
- 单一行业、城市与平台标准区间可尝试点选；行业多选及自定义数值区间在卡片层核对，避免强制选一个窄标签漏掉机会。保留页面既有条件，任务只扫描当前可见筛选结果。
- 多关键词在自动筛选模式下逐个搜索并去重；关闭自动点选时，关键词仅核对当前列表。
- 城市控件与异步选项分别最多等待 10 秒，在城市容器内精确定位；排除卡片与当前城市标签的同名文字。已选中城市不重复点击，点击后核对标签更新。元素不存在/不唯一即停止，提示手动设置网页条件后关闭自动点选；不会随机选择相似按钮。
- 详情页及聊天头必须能同时核对岗位和公司；无法识别时返回 `RECIPIENT_MISMATCH`，不继续发送。
- 活跃状态只有“刚刚活跃、今日活跃、今天活跃、刚刚在线、在线、正在活跃”通过；隐藏状态和无法解析的数值按未知跳过。
- 支持按钮翻页及有界滚动加载。网页长时间未更新时停止；无限列表每轮仍受扫描数与批次数限制。
- 网申模式支持用户指定 HTTPS 页上的明确 label 文本字段；已有内容不覆盖，不自动上传文件、不勾选协议、不提交。
- 验证码/登录弹窗由用户人工完成；异常后重新启动。保留草稿和不确定发送的岗位不会自动重复联系。

常用错误码：`INVALID_CONFIG / INVALID_TEMPLATE / ALREADY_RUNNING / STALE_CONFIRMATION / FILTER_NOT_FOUND / FILTER_NOT_READY / FILTER_AMBIGUOUS / FILTER_NOT_APPLIED / PAGE_LOADING / LOGIN_REQUIRED / JOB_LIST_NOT_FOUND / LOGIN_OR_VERIFICATION / RECIPIENT_MISMATCH / EXISTING_DRAFT / DRAFT_CHANGED / SEND_UNCERTAIN / BROWSER_ERROR`。

若出现“找不到唯一选项成都”：先使用更新后的 EXE。若提示 `PAGE_LOADING`，让专用 Edge 的职位列表稳定显示后再启动；若提示 `LOGIN_REQUIRED`，在该专用窗口登录。也可在网页手动选好成都，再取消“自动点选网页筛选器”，从当前结果列表继续核对。这里不会因为找不到筛选器而默默放宽城市条件。

## 开发与验证

```powershell
.\.venv-pack\Scripts\python.exe -m pip install -r requirements-pack.txt
.\.venv-pack\Scripts\python.exe -m pytest -q tests/test_job_automation.py tests/test_job_browser_cdp.py tests/test_jobs_frontend.py
.\.venv-pack\Scripts\python.exe -m engine.jobs --config "$env:APPDATA\InterviewMonkey\jobs-config.json" --demo
.\.venv-pack\Scripts\python.exe -m PyInstaller --noconfirm 面试猴.spec
```

测试使用本机安装的 Edge `channel="msedge"`，不需要下载 Chromium。包含真实 CDP 接管/断开、真实 DOM 筛选、收发确认、暂停停止、失效确认、消息不确定防重试、配置持久化和完整前端回调联调。

CDP 接入参考 [Playwright 官方 BrowserType 文档](https://playwright.dev/python/docs/api/class-browsertype#browser-type-connect-over-cdp)及[官方 Python 项目](https://github.com/microsoft/playwright-python)。

## EXE 本地冒烟（无需调试端口）

```powershell
$report = Join-Path (Get-Location) 'logs\jobs-smoke.json'
$test = Start-Process -FilePath '.\面试猴.exe' `
  -ArgumentList @('--smoke-jobs', '--smoke-output', ('"' + $report + '"')) `
  -WindowStyle Hidden -Wait -PassThru
$test.ExitCode
Get-Content -LiteralPath $report -Encoding utf8
```

`--smoke-jobs` 在正常窗口、ASR、LLM 和个人配置初始化前分流。它使用临时目录与独立的无界面 Edge，所有页面请求由本地虚构夹具响应，不连接 9222、不启用额外调试服务端、不触碰真实招聘者，也不覆盖原配置。

9 项检查覆盖扫描、打开沟通确认、暂停/恢复、暂停中拒绝确认、第二次发送确认、本地新增消息、跳过不活跃招聘者、完成计数、停止及浏览器释放等行为。正常结果为 `ok:true`、`frozen:true`、扫描 4 / 跳过 3 / 处理 1 / 本地发送 1，第二轮停止后无发出消息；退出码为 0。失败写入 `error`，退出码为 1。

此入口验证实际打包依赖和任务流程；GUI 渲染由 `tests/test_jobs_frontend.py` 单独联调，真实招聘平台仍需在稳定、已登录的页面验证，不能用本地结果代替。
