"""二次核对岗位卡片。筛选条件启用但数据未知时跳过，不把未知当作符合。"""
import re


def numeric_range(text, kind):
    text = text.replace(" ", "").replace("～", "-").replace("至", "-")
    if kind == "experience" and ("不限" in text or "经验不限" in text):
        return 0, float("inf")
    if kind == "experience" and ("应届" in text or "在校" in text):
        return 0, 0
    pattern = r"(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)" + (r"[kK]" if kind == "salary_k" else r"[年人]")
    found = re.search(pattern, text)
    if found:
        return float(found[1]), float(found[2])
    found = re.search(r"(\d+)([年人])(以上|以下)", text)
    if found:
        return (float(found[1]), float("inf")) if found[3] == "以上" else (0, float(found[1]))
    found = re.search(r"(\d+)年", text) if kind == "experience" else None
    return (float(found[1]), float(found[1])) if found else None


def skip_reason(job, config):
    title = job.get("title", "").casefold()
    if not title or not job.get("url"):
        return "岗位标题或链接缺失"
    if config["keywords"] and not any(k.casefold() in title for k in config["keywords"]):
        return "关键词不匹配"
    if config["city"] and config["city"] not in job.get("city", ""):
        return "城市不匹配或未显示"
    if config["industries"] and not any(k in job.get("industry", "") for k in config["industries"]):
        return "行业不匹配或未显示"
    for field in ("experience", "salary_k", "company_size"):
        bounds = config[field]
        if bounds["min"] is None and bounds["max"] is None:
            continue
        actual = numeric_range(job.get(field, ""), field)
        if actual is None:
            return field + "未显示可核对区间"
        # 区间有交集即符合；薪资单位为月薪 K，额外月数不计入月薪。
        lo = bounds["min"] if bounds["min"] is not None else 0
        hi = bounds["max"] if bounds["max"] is not None else float("inf")
        if actual[1] < lo or actual[0] > hi:
            return field + "不匹配"
    active = job.get("activity", "").strip()
    if config["active_only"] and not re.search(r"^(刚刚活跃|今日活跃|今天活跃|刚刚在线|在线|正在活跃)$", active):
        return "招聘者不活跃或活跃状态未显示"
    return ""
