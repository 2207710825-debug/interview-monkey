"""配置验证、模板展开及本地原子保存。没有 eval，也不访问用户简历。"""
import copy
import json
import string
from pathlib import Path
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator

SCHEMA = json.loads(Path(__file__).with_name("config.schema.json").read_text(encoding="utf-8"))
DEFAULT_CONFIG = {
    "version": 1, "mode": "recruitment", "cdp_url": "http://127.0.0.1:9222",
    "target_url": "https://www.zhipin.com/web/geek/job", "industries": [],
    "keywords": [], "city": "", "experience": {"min": None, "max": None},
    "salary_k": {"min": None, "max": None}, "company_size": {"min": None, "max": None},
    "active_only": True, "apply_filters": True,
    "greeting": "您好，我关注贵公司的{岗位名称}岗位，核心技术栈是{核心技术栈}，希望有机会进一步沟通。",
    "variables": {"工作年限": "", "核心技术栈": ""},
    "send_mode": "confirm", "interval_seconds": 30, "max_jobs": 20, "max_pages": 3,
    "form_fields": {},
}


class JobError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def render_greeting(template, variables):
    """只允许简单名称占位符，禁止属性访问、下标和格式表达式。"""
    try:
        chunks = []
        for literal, name, spec, conversion in string.Formatter().parse(template):
            chunks.append(literal)
            if name is not None:
                if spec or conversion or name not in variables or any(c in name for c in ".[]"):
                    raise ValueError("未知或不支持的变量：" + name)
                value = str(variables[name]).strip()
                if not value:
                    raise ValueError("请填写模板变量：" + name)
                chunks.append(value)
        text = "".join(chunks)
        if not text.strip() or len(text) > 2000:
            raise ValueError("话术不能为空且不能超过 2000 字")
        return text
    except ValueError as exc:
        raise JobError("INVALID_TEMPLATE", str(exc)) from exc


def validate_config(value, *, for_run=False, allow_local=False):
    value = copy.deepcopy(value)
    errors = sorted(Draft202012Validator(SCHEMA).iter_errors(value), key=lambda e: str(e.path))
    if errors:
        err = errors[0]
        raise JobError("INVALID_CONFIG", ".".join(map(str, err.path)) + ": " + err.message)
    endpoint = urlsplit(value["cdp_url"])
    try:
        if not endpoint.port or endpoint.port > 65535:
            raise ValueError()
    except ValueError as exc:
        raise JobError("INVALID_CONFIG", "CDP 端口须为 1–65535") from exc
    target = urlsplit(value["target_url"])
    local = allow_local and target.hostname in ("127.0.0.1", "localhost") and target.scheme == "http"
    if not local and (target.scheme != "https" or not target.hostname or target.username or target.password):
        raise JobError("INVALID_CONFIG", "目标页面须为不含凭据的 HTTPS 地址")
    if value["mode"] == "recruitment" and not local and target.hostname != "www.zhipin.com":
        raise JobError("INVALID_CONFIG", "当前招聘平台适配器仅支持 www.zhipin.com")
    for key in ("experience", "salary_k", "company_size"):
        lo, hi = value[key]["min"], value[key]["max"]
        if lo is not None and hi is not None and lo > hi:
            raise JobError("INVALID_CONFIG", key + "：下限不能大于上限")
    if for_run and value["mode"] == "recruitment":
        render_greeting(value["greeting"], {**value["variables"], "岗位名称": "示例岗位", "公司名称": "示例公司"})
    if for_run and value["mode"] == "application" and not value["form_fields"]:
        raise JobError("INVALID_CONFIG", "请先配置网申字段（字段标签 → 填写内容）")
    return value


class JobConfigStore:
    def __init__(self, directory):
        self.path = Path(directory) / "jobs-config.json"

    def load(self):
        if not self.path.exists():
            return copy.deepcopy(DEFAULT_CONFIG)
        try:
            return validate_config(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise JobError("CONFIG_READ_FAILED", "岗位配置无法读取，请检查 jobs-config.json") from exc

    def save(self, config):
        config = validate_config(config)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        return config
