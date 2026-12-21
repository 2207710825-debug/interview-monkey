# 面试猴 · 更新日志（CHANGELOG）

> 版本号遵循语义化版本：`主版本.次版本.修订号`（major.minor.patch）
> 每次发版用 `python release.py --version x.y.z --note "..."` 自动记录，同时快照源码到 `versions/` 目录。

## [1.6.0] - 2026-12-21

### 新增 —— 实时页「我的知识库」
- 实时回答界面底栏新增「📚 我的知识库」按钮与弹窗：左侧知识点列表，右侧标题 / 侧重点关键词 / 内容编辑器，支持新建、修改、删除，保存立即生效
- 支持导入 PDF / DOCX / TXT / MD 文件或批量粘贴：PDF 用 pypdf 提取文字并做 NFKC 与 CJK 部首归一；按章节标题（一、/📌/▌/含 ｜ 的项目行）、Markdown `#` 标题或空行自动拆成多条知识点；导入后可在列表逐条点开补充侧重点
- 资料导入时自动去除电话、邮箱、年龄、籍贯、政治面貌、出生年月、姓名等联系方式行/片段（保留求职意向等其余内容）；超长文档自动按 1.2 万字分卷，单条上限 2 万字
- 新增本地持久化 `engine/realtime/focus_kb.py`：知识点保存在 `%APPDATA%\InterviewMonkey\knowledgeocus_kb.json`（原子写入，最多 500 条），支持 `MH_FOCUS_KB_PATH` 覆盖，不写入仓库或 exe
- 回答围绕侧重点展开：每次回答按当前问题 + 最近上下文匹配知识点（标题/侧重点加权），命中后以优先级最高的【我的知识库 · 用户侧重点】段落注入提示词，要求模型围绕用户填写的侧重点补充细节、方案和例子；无关问题不会硬套
- 回答来源面板会显示命中的「我的知识库」条目（含侧重点和内容摘录）；`low_confidence` 判定把命中知识库视为有效依据
- 新增接口：`GET/POST /api/focus-kb`、`PUT/DELETE /api/focus-kb/{entry_id}`、`POST /api/focus-kb/import`、`POST /api/focus-kb/import-file`（base64 上传 PDF/DOCX/TXT/MD）；`/api/status` 增加 `focus_kb_entries`
- 新增 `tests/test_realtime_focus_kb.py`：本地持久化 CRUD、TXT/MD/PDF/DOCX 导入与章节拆分、联系方式清洗、问题与上下文匹配、提示词注入与来源展示、无关问题不注入、接口与状态计数

## [1.5.0] - 2026-12-17

### 语音识别优化 —— 中英文混合与技术缩写
- 第二遍 SenseVoice 固定使用中文语种（默认 `zh`，可用 `MH_SENSEVOICE_LANG` 覆盖）：实测同一批真实录音片段，中英混说时技术缩写保留更完整（例如 auto 会把 ReID 吞成 ID，zh 能保留 ReID/SAM）
- 技术词库从 170 条扩展到 243 条，重点补充边缘部署 / 检测跟踪 / 3D 视觉 / 大模型高频缩写：RK3588、RK3568、RKNN、NPU、INT8、FP16、BF16、ONNX Runtime、TensorRT、ReID、OSNet、DeepOCSORT、ByteTrack、MobileNetV3、YOLO、YOLOv8s、MoE、BEV、VSLAM、BEVFormer、ORB-SLAM3、LIO-SAM、FAST-LIO、Open3D、ROS2、LoRA、vLLM、GGUF、SenseVoice、BM25、FAISS、RT-DETR、DINOv2、Qwen-VL、RMSNorm、开集、闭集、开放词汇 等
- 新增常见误识别别名：优乐 / 优lo / 优o → YOLO，RID → ReID，mobile net v3 → MobileNetV3，R K 3588 → RK3588，ON NX → ONNX，Tensor RT → TensorRT，Deep O Sort → DeepOCSORT 等；英文别名增加词边界，避免替换单词内部
- 数字/缩写归一增强：空格分隔的 `R K 3 5 8 8` → RK3588、`I N T 8` → INT8、`F P 16` → FP16；YOLO 版本号兼容中文与无 v 写法且不再受中文紧邻导致的 `` 失效影响
- 拉丁术语统一大小写规范（transformer → Transformer、reID → ReID、Vslam → VSLAM、sam → SAM 等）；mAP 特例跳过大小写归一，避免把普通英文 map（feature map）误改
- 流式解码热词权重 `hotword_boost` 从 1.5 提升到 2.0
- 两遍融合：默认仍以 SenseVoice 为准；当第一遍流式结果在长度接近的情况下明显保留更多加权技术术语时采用第一遍结果，避免缩写被第二遍改写丢掉
- 过滤短促英文幻听与纯标点噪声（Yeah. / The. / Okay. / Oh. / H. / 2. / . 等），在进入转写记录与界面之前丢弃；对历史去重样本 522 条可过滤 79 条噪声
- 词库回归用例同步扩充到 243 条；新增 ITN、混说纠错、噪声过滤、两遍选择等测试

## [1.4.1] - 2026-12-17

### 录音与逐字稿改存到程序目录
- 录音文件默认保存到 `E:\面试猴\面试猴-app\recordings\`（打包运行为 exe 所在目录），不再写入 `%APPDATA%`
- 逐字稿导出默认保存到 `E:\面试猴\面试猴-app\exports\`，提示条和「打开文件夹」按钮同步指向新目录
- 新增 `engine/app_paths.py`：源码运行取项目根目录，PyInstaller 单文件运行取 exe 所在目录；`MH_RECORDINGS_DIR` / `MH_EXPORT_DIR` 环境变量仍可覆盖
- 旧 `%APPDATA%\InterviewMonkey\recordings`、`exports` 中已有的文件已迁移到新目录
- 点击「● 录音」固定使用双通道：未采集时自动选择「系统声音 + 麦克风（完整对话）」开始采集；如果当前采集只选了单边音源，会自动重启为双通道再录音，保证录音同时包含系统声音和本机麦克风声音（分别输出 `系统声音.wav` 和 `麦克风.wav`）
- `/api/status` 新增 `mode` 字段，界面据此判断当前采集是否已包含双方声道
- 新增源码/打包两种运行模式下默认目录定位的回归测试

## [1.4.0] - 2026-12-17

### 逐字稿优化 —— 同时记录双方声音 + Excel 问答表
- 默认采集音源改为「系统声音 + 麦克风（完整对话）」：逐字稿同时包含对方（系统声音）和我的声音（麦克风）；仍可手动切换仅对方、仅我的声音或麦克风提问
- 音源选项文案更明确，避免误选“仅系统声音”导致逐字稿缺少自己说的话
- 逐字稿默认导出为真正的 Excel `.xlsx`：列为 **时间 / 说话人 / 音频文字 / 问题 / 回答**，设置列宽、自动换行、表头样式、冻结首行和筛选，不再出现时间列显示 `#######`
- 实时问答按 `utterance_id` 自动挂到对应的转写行：同一行显示问题与回答；手动输入的问题没有对应转写，单独成行
- 回答写入表格前去掉 Markdown 标记（`**`、标题、反引号），保留换行与要点，单元格内更干净
- 时间仍按每句话 `start_ms` 还原为本机墙钟时间；说话人列区分「对方」/「我」
- `POST /api/sessions/{id}/export` 默认 `.xlsx`，支持 `?format=csv` 导出同样五列的 UTF-8 BOM CSV
- 新增 `openpyxl==3.1.5` 到打包依赖；补充双通道采集、五列表格、问答关联、手动提问行与默认音源回归测试

## [1.3.0] - 2026-12-16

### 新增 —— 本机录音与逐字稿导出
- 新增实时录音：实时页底栏「● 录音」按钮把送往 ASR 的同一份 16 kHz 单声道音频写成本机 WAV，系统声音与麦克风分别保存；未开始采集时点击会同时开始采集
- 停止采集时自动结束录音并保留已录文件；状态栏返回 `recording` / `recordings` / `recordings_dir`，录音默认保存在 `%APPDATA%\InterviewMonkey\recordings\`
- 新增逐字稿导出：底栏「导出逐字稿」或停止采集时自动把当前会话转写保存为 CSV，两列为 **时间 / 音频文字**（与 Excel 表格一致），UTF-8 BOM 编码可直接用 Excel 打开
- 逐字稿时间按每句话 `start_ms` 还原为本机墙钟时间（精确到秒），相邻句子保持原始语音间隔
- 导出默认保存在 `%APPDATA%\InterviewMonkey\exports\`；保存提示可点击打开所在文件夹（`/api/open-folder`，只允许打开导出/录音目录）
- 新增接口：`POST /api/recording/start`、`POST /api/recording/stop`、`POST /api/sessions/{session_id}/export`、`POST /api/open-folder`；`POST /api/capture/start` 支持 `record: true`，`POST /api/capture/stop` 默认自动导出逐字稿（暂停时不导出）
- 新增 `tests/test_realtime_recording_export.py`：WAV 写入与分通道、录音 tap、运行时录音启停、CSV 列名/时间/编码、接口与自动导出

## [1.2.3] - 2026-12-11

### 简历个性化与问答区透明度修复
- 新增个人简历导入：`import_resume.py` 把 DOCX 拆成本机简历片段与候选人背景，实时回答在项目/技能问题中优先引用真实项目；电话、邮箱、年龄、籍贯、政治面貌等联系方式不会写入索引
- 新增候选人背景注入：每次回答只在提示词里带一段简短背景，简历原文仍走本地检索，问题与经历无关时不会主动提
- 修复实时页背景调节只改变卡片的问题：发送框上方的整块问答区（时间线底板、上下文栏、提示条）现在都随 ◐ 滑块变化，发送框和底部状态栏保持不变
- 新增简历导入回归测试：索引加载、背景注入、上下文预算

## [1.2.2] - 2026-11-30

### 界面 —— 实时问答透明背景、自动滚动、底部状态栏
- 新增单实例保护：重复启动时恢复已有窗口并退出新进程，避免多套 WebView2/ASR 同时占用内存造成拖动卡顿和任务栏 `(2)`
- 窗口拖动改为 Windows 原生 HTCAPTION 拖拽，避免 pywebview 每个 mousemove 走 JS→Python IPC 造成的左右移动延迟
- 背景不透明度调节移到实时问答界面底部：◐ 背景按钮打开滑块，**只调节发送框上方的问答/上下文文本区**，发送框和底部状态栏保持不变；回答区设置独立记住
- 回答去 AI 味：重写实时/陪练提示词，像有经验的工程师当面解释；禁止“首先/其次/最后/综上所述/希望对你有帮助”等套话，去掉“已按【…】理解”式开场、正文来源 ID 和“（通用知识）”标签
- 重点加粗：提示词要求每条回答只给 2～4 处关键术语/阈值加粗；实时页用白色高亮粗体呈现，避免整段话平淡
- 修复 WebView2 透明窗口露出窗体白底：桌面采样图不再通过 iframe 页面 CSS 传递，而是直接设为 WinForms 窗体 `BackgroundImage`；页面和 iframe 的透明区域都能稳定看到桌面
- 修复 iframe 因根节点 `color-scheme: dark` 被 Chromium 铺一层不透明深色 canvas 的问题；主窗口 iframe 和实时页都改为 normal，仅表单控件保持 dark，桌面采样背景可以真正透出
- 实时页和主窗口的大面积底板改为透明/低不透明度玻璃：问答区、上下文栏、输入区、侧边栏和底部状态栏都能透出桌面背景
- 顶部状态栏整体移到底部：采集/ASR/笔记/术语/模型/TTFT 状态、音源与开始/暂停/停止等控制仍在，但不再占用问答区顶部空间
- 新增任务栏图标隐藏/显示：默认隐藏（切换结果会写入本机配置），顶栏 ◌ 按钮或全局 `Ctrl+Shift+H` 恢复；隐藏后仍可用 `Ctrl+Shift+↑` 恢复窗口
- 问答卡片从顶部开始排列，减少首条问答前的空白；实时页顶部留给问答内容
- 新增“自动滚动”开关（默认开）：新回答/流式 token 到达时自动跟随到底部；手动向上滚动会立即暂停并显示“回到最新”
- 增加 MutationObserver 兜底与滚动条样式，避免流式渲染时漏掉自动滚动
- 主窗口侧边栏、工具栏和内容区同步降低底板不透明度，输入框/按钮保持可读的玻璃层

## [1.2.1] - 2026-11-28

### 修复 —— 导入 API Key 后实时问答仍显示 Ollama / 连接失败
- 根因：桌面主进程在导入 `realtime_server` 时就创建了实时 FastAPI app；设置页保存 DeepSeek Key 后，旧服务仍持有启动时的 `config.yaml` Ollama provider，直到重启应用才生效
- 设置保存后通过 `BackgroundRealtimeServer.reload_llm_config()` 原地热切换 provider，无需重启；正在运行的采集管线共用同一个 service 对象，也会立即使用新模型
- 实时服务增加 config.json / config.yaml 指纹监测，在每次 HTTP 请求前自动重载；直接改配置文件也能生效
- 明确区分“配置不完整”和“连接失败”：选择 DeepSeek 但没保存 Key 时不再静默退回 Ollama，状态栏显示 `⚠ 配置不完整`，回答时提示去设置页填写 Key
- LLM 网络错误现在包含实际请求的 endpoint 和模型名（不含 Key），避免再把云端配置问题误认为本地 Ollama 连接失败
- 设置页保存后通过 iframe `postMessage` 立即刷新实时页模型标签，不再显示“下次打开自动生效”
- 新增 `tests/test_app_llm_config.py` 覆盖 provider 选择、缺 Key、热切换和可操作错误

### 新增 —— Windows 敏感窗口捕获保护
- pywebview 主窗口在 `before_show` 阶段设置 Display Affinity，并在恢复、跨屏、句柄重建后重申
- 每 2 秒回查一次实际 affinity；属性被清除时自动修复，失败信息写入 `app.log`
- 早期 Electron 入口同步启用 `BrowserWindow.setContentProtection(true)`

### 新增 —— 启动失败不再「双击没反应」
- 新增 `check_webview2()`：启动前用 WebView2Loader 的 C API 探测运行时（不依赖 .NET 包装层），拿不到就弹原生消息框给出下载地址
- `main()` 捕获 `webview.start()` 异常并弹框说明，避免窗口一闪而过
- 新增 15 秒 watchdog：`webview.start()` 既不抛错、窗口也不出现时，明确提示卡在哪一步、给三条可执行建议
- `tools/wv2_env_check.py`、`tools/wv2_version_check.py`：独立诊断脚本，用来区分「运行时坏了」还是「pywebview 包装层不兼容」

### 排查记录 —— 窗口起不来的真因
实测环境：Windows 11 Build 26200 + pywebview 6.2.1 + WebView2 Runtime 157.0.4341.42。

现象：`webview.start()` 不报错，窗口不出现，`evaluate_js` 抛 `Main window failed to start`；
.NET 侧报 `Couldn't find a compatible Webview2 Runtime (0x80070002)`。

定位结论：
- 同一台机器用**原生 COM API** 调 `CreateCoreWebView2EnvironmentWithOptions` **成功**（`errorCode=0`）
- `WebView2Loader.dll` 的 `GetAvailableCoreWebView2BrowserVersionString` 能正确返回 `157.0.4341.42`
- 把 `Microsoft.Web.WebView2.Core.dll` 从 1.0.3856.49 升到 1.0.4314.35 后错误完全不变

→ 运行时健康，故障在 pywebview 的 .NET 包装层，与本项目代码、配置持久化、流式输出均无关。

---

## [1.1.0] - 2026-11-10

**一句话：启动不用重填 Key，开口问话 5ms 见字。**

### 新增 —— 配置持久化（痛点 1）
- 新增 `engine/config_store.py`：JSON 配置持久化，原子写入（临时文件 + `os.replace`），断电/崩溃不会写出半个文件
- schema 版本号 + 默认值合并，老配置升上来不丢字段；损坏配置静默回落默认值
- 保存语义改为**合并式 patch**：`save({"top_k": 5})` 只动检索条数，其余原样保留
- 界面只拿脱敏视图：`has_key` / `key_masked`（`sk-a****wxyz`），API Key 明文永不下发前端
- `save_config` 收到空 Key 时**沿用已存 Key**，解决「改个检索条数就把 Key 抹掉」
- 新增 `bootstrap()`：启动即探测 Ollama（`/api/tags`）与云端 Key，返回一句人话就绪说明
- 新增 `probe_backends()` / `auto_pick_provider()`：`auto` 模式下本地 Ollama 可用就自动切过去
- 界面：Key 输入框用 placeholder 显示「已保存：sk-a****wxyz」，留空 = 沿用；新增 Base URL、检索条数、重新检测按钮、启动就绪提示条

### 新增 —— 流式问答（痛点 2）
- 新增 `OllamaBackend.generate_stream()`：NDJSON 逐行解析，`done:true` 收尾
- 新增 `OpenAICompatBackend.generate_stream()`：SSE `data:` 逐帧解析，`[DONE]` 收尾；兼容部分网关返回整包 `message` 的情况
- 新增 `RuleBasedBackend.generate_stream()`：规则兜底也按行吐，界面表现一致
- 新增 `Assistant.ask_stream()`：检索 → 流式推理，`on_chunk` 回调逐段吐字，返回值仍是完整答案
- 三级降级链路：主后端 → 本地 Ollama → 规则兜底，任一环节失败自动往下走，用户只看到一句提示
- `[SKIP]` 流式判定：缓冲前 6 字符再判断是否为跳过标记，标记本身一次都不会闪到界面上
- 主进程新增 `ask_stream(text, recent)`：后台线程跑推理，用 `evaluate_js` 把增量反向推给渲染端（绕开 js_api 请求-响应模型），每轮带自增 `stream_id`，过期流自动丢弃
- Prompt 改为关键词先行：首行 3 个关键词（≤15 字），空行后再展开 3 个要点
- 渲染端：首行关键词 19px 加粗高亮，正文带闪烁光标；`requestAnimationFrame` 合帧，避免逐字刷 DOM
- Base URL 可在界面覆盖，接自建/中转网关不用改代码

### 新增 —— VAD 防误触（痛点 2.4）
- `VAD_SILENCE` 环境变量可调断句静音阈值，默认 0.8s
- 前端四道门槛：①去标点后 <4 字的口头语不问 ②作答中新问题排队不打断 ③同一句 1.2s 内重复定稿只认一次 ④排队句与上一句相同则丢弃

### 新增 —— 测试
- `test_config_persist.py`：7 个场景（首次启动 / 保存 / 模拟重启 / 脱敏 / 只改条数不丢 Key / 老配置兼容 / 损坏兜底）
- `test_stream_e2e.py`：假 Ollama 服务验证首字延迟、逐字回调、内容一致、SKIP 不泄漏、降级兜底
- 真实环境冒烟：主程序导入、配置跨实例持久化、三 Provider 后端构建、自定义 Base URL、无 Key 规则兜底，11 项全通过

### 实测（`test_stream_e2e.py`，假 Ollama 每字 60ms）
| 指标 | 全量等待 | 流式 |
|---|---|---|
| 首字可见 | 3.944s | **0.005s** |
| 回调次数 | 1 | 65 |
| 内容一致性 | ✓ | ✓ |
| SKIP 标记泄漏 | — | 0 次 |

---

## [1.0.0] - 2026-11-08

### 新增
- Electron 主进程 + preload + 渲染端三层架构（`src/main.js`、`src/preload.js`、`renderer/index.html`）
- 实时录音转文字（Web Speech API）
- 实时提取：高频关键词、数字/金额/时间、已确认结论、待办事项
- 疑问解答：本地关键词检索返回相关片段
- 自动生成会议纪要，可复制 / 下载 txt
- 会议记录持久化到本地 `userData/meetings.json`

### 基线说明
- 首个可运行版本，作为版本管理基线。
- 后续 Python 侧修复（Ollama 引擎对接、404 修复、语音识别诊断脚本 diag_sr 系列）将随 1.0.1+ 版本正式记录。
