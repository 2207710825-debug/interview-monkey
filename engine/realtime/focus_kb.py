"""实时问答「我的知识库」：本机持久化的用户侧重点知识条目。

每条知识点包含标题、侧重点（可选）和正文。实时回答前会按当前问题与最近
上下文做轻量匹配，把命中的知识点作为高优先级「用户侧重点」注入提示词，
让模型围绕用户写下的重点展开；条目可随时新增、修改、删除或从 TXT/MD 导入，
默认保存在 %APPDATA%\\InterviewMonkey\\knowledge\\focus_kb.json。
"""
from __future__ import annotations

import io
import json
import os
import re
import threading
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

MAX_ENTRIES = 500
MAX_TITLE = 120
MAX_FOCUS = 400
MAX_CONTENT = 20000
MAX_IMPORT_TEXT = 200000

_LATIN_TOKEN = re.compile(r"[a-z0-9][a-z0-9+.#/_-]*")
_CJK_RUN = re.compile(r"[一-鿿]+")
_HEADING = re.compile(r"^\s{0,3}#{1,4}\s+\S")
_DOC_HEADING = re.compile(
    r"^(?:[一二三四五六七八九十]+[、.．]|📌|▌|[（(][一二三四五六七八九十]+[）)])|"
    r"^.{2,60}[｜|].{2,40}$"
)
_CONTACT_LINE = re.compile(
    r"1[3-9]\d{9}|[\w.+-]+@[\w.-]+\.\w+|"
    r"(?:姓\s*名|出\s*生\s*年\s*月|籍\s*贯|年\s*龄|性\s*别|电\s*话|邮\s*箱|"
    r"政\s*治\s*面\s*貌)\s*[:：]\s*[^\s]+(?:\s*岁)?",
    re.IGNORECASE,
)

_STOP_TOKENS = {
    "怎么", "什么", "如何", "可以", "这个", "那个", "我们", "你们", "一下",
    "一个", "以及", "进行", "使用", "支持", "通过", "问题", "介绍", "说说",
    "哪些", "区别", "方法", "原理", "作用", "优点", "缺点", "为什", "么样",
    "是否", "有没", "没有", "时候", "关于", "然后", "就是", "还是", "或者",
    "the", "and", "for", "with", "this", "that", "you", "your", "how", "why",
    "what", "can", "are", "is", "to", "of", "in", "on",
}


def default_focus_kb_path() -> Path:
    override = os.environ.get("MH_FOCUS_KB_PATH")
    if override:
        return Path(override).expanduser()
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".config"
    return base / "InterviewMonkey" / "knowledge" / "focus_kb.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _tokens(text: str) -> set[str]:
    lowered = (text or "").casefold()
    result: set[str] = set()
    for token in _LATIN_TOKEN.findall(lowered):
        if len(token) >= 2 and token not in _STOP_TOKENS:
            result.add(token)
    for run in _CJK_RUN.findall(lowered):
        for index in range(len(run) - 1):
            bigram = run[index:index + 2]
            if bigram not in _STOP_TOKENS:
                result.add(bigram)
    return result


def split_import_text(filename: str, text: str) -> list[tuple[str, str]]:
    """把导入的 TXT/MD 拆成若干 (标题, 正文) 知识点。

    优先按 Markdown 标题（#~####）拆分；没有标题时按空行分块；只有一块时
    整篇作为一个知识点，标题取文件名。
    """
    content = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not content:
        return []
    stem = Path(filename or "").stem.strip() or "导入的知识点"
    lines = content.split("\n")
    heading_indexes = [i for i, line in enumerate(lines) if _HEADING.match(line)]
    sections: list[tuple[str, str]] = []
    if heading_indexes:
        prefix = "\n".join(lines[:heading_indexes[0]]).strip()
        if prefix:
            sections.append((stem, prefix))
        for idx, start in enumerate(heading_indexes):
            end = heading_indexes[idx + 1] if idx + 1 < len(heading_indexes) else len(lines)
            title = re.sub(r"^\s{0,3}#{1,4}\s+", "", lines[start]).strip()
            body = "\n".join(lines[start + 1:end]).strip()
            if body:
                sections.append((title or stem, body))
    else:
        blocks = [block.strip() for block in re.split(r"\n\s*\n+", content) if block.strip()]
        if len(blocks) > 1:
            for block in blocks:
                first_line = block.split("\n", 1)[0].strip()
                title = re.sub(r"^[\s\-*•]+", "", first_line)[:40] or stem
                sections.append((title, block))
        else:
            sections.append((stem, content))
    cleaned: list[tuple[str, str]] = []
    for title, body in sections:
        body = body.strip()
        if not body:
            continue
        cleaned.append(((title or stem).strip()[:MAX_TITLE], body[:MAX_CONTENT]))
    return cleaned


def strip_contact_info(text: str) -> str:
    """导入资料时去掉电话、邮箱、年龄、籍贯、政治面貌等联系方式行/片段。"""
    lines: list[str] = []
    for line in str(text or "").splitlines():
        cleaned = _CONTACT_LINE.sub(" ", line)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
        if cleaned:
            lines.append(cleaned)
        elif not str(line).strip():
            lines.append("")
    result = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", result).strip()


_CJK_RADICAL_FIX = str.maketrans({
    "⻅": "见", "⻆": "角", "⻋": "车", "⻓": "长",
    "⻔": "门", "⻛": "风", "⻣": "骨", "⻬": "齐",
})


def extract_document_text(filename: str, data: bytes) -> str:
    """从 TXT / MD / PDF / DOCX 字节中提取纯文本（PDF 做 NFKC 归一化）。"""
    suffix = Path(filename or "").suffix.lower()
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            pages = [(page.extract_text() or "") for page in reader.pages]
        except Exception as exc:
            raise ValueError(f"读取 PDF 失败：{exc}") from exc
        text = "\n".join(pages)
    elif suffix == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                root = ET.fromstring(archive.read("word/document.xml"))
            lines: list[str] = []
            for paragraph in root.iter(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"
            ):
                parts: list[str] = []
                for node in paragraph.iter():
                    tag = node.tag.rsplit("}", 1)[-1]
                    if tag == "t" and node.text:
                        parts.append(node.text)
                    elif tag == "tab":
                        parts.append("\t")
                    elif tag == "br":
                        parts.append("\n")
                line = "".join(parts).strip()
                if line:
                    lines.append(line)
            text = "\n".join(lines)
        except Exception as exc:
            raise ValueError(f"读取 DOCX 失败：{exc}") from exc
    elif suffix in {".txt", ".md", ".markdown", ""}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = data.decode("gb18030")
            except UnicodeDecodeError as exc:
                raise ValueError("文件编码无法识别，请另存为 UTF-8 文本") from exc
    else:
        raise ValueError("仅支持 TXT / MD / PDF / DOCX 文件")
    text = unicodedata.normalize("NFKC", text or "")
    text = text.translate(_CJK_RADICAL_FIX)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    return text.strip()


def _split_long_body(title: str, body: str) -> list[tuple[str, str]]:
    body = body.strip()
    if len(body) <= MAX_CONTENT:
        return [(title[:MAX_TITLE] or "导入的知识点", body)]
    chunks: list[str] = []
    current = ""
    for paragraph in body.split("\n"):
        if current and len(current) + len(paragraph) + 1 > 12000:
            chunks.append(current.strip())
            current = paragraph
        else:
            current = f"{current}\n{paragraph}" if current else paragraph
    if current.strip():
        chunks.append(current.strip())
    return [
        (f"{title[:MAX_TITLE - 8]}（{index}/{len(chunks)}）"[:MAX_TITLE], chunk)
        for index, chunk in enumerate(chunks, 1)
    ]


def split_document_text(filename: str, text: str) -> list[tuple[str, str]]:
    """按章节/项目标题把 PDF/DOCX 文本拆成知识点；没有标题时按段落分块。"""
    content = (text or "").strip()
    if not content:
        return []
    stem = Path(filename or "").stem.strip() or "导入的知识点"
    lines = content.split("\n")
    starts = [
        index for index, line in enumerate(lines)
        if _DOC_HEADING.search(line.strip()) or _HEADING.match(line)
    ]
    sections: list[tuple[str, str]] = []
    if starts:
        prefix = "\n".join(lines[:starts[0]]).strip()
        if prefix:
            sections.append((stem, prefix))
        for idx, start in enumerate(starts):
            end = starts[idx + 1] if idx + 1 < len(starts) else len(lines)
            title = re.sub(r"^#{1,4}\s+|^▌\s*", "", lines[start].strip()).strip()
            body = "\n".join(lines[start + 1:end]).strip()
            if not body:
                continue
            sections.append((title[:MAX_TITLE] or stem, body))
    else:
        blocks = [block.strip() for block in re.split(r"\n\s*\n+", content) if block.strip()]
        merged: list[str] = []
        for block in blocks:
            if merged and len(block) < 30:
                merged[-1] = merged[-1] + "\n" + block
            else:
                merged.append(block)
        if len(merged) > 1:
            for block in merged:
                first_line = re.sub(r"^[\s\-*•]+", "", block.split("\n", 1)[0]).strip()
                sections.append((first_line[:40] or stem, block))
        else:
            sections.append((stem, content))
    result: list[tuple[str, str]] = []
    for title, body in sections:
        result.extend(_split_long_body(title or stem, body))
    return result


class FocusKnowledgeStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else default_focus_kb_path()
        self._lock = threading.Lock()

    # ---------- 读写 ----------
    def _read_unlocked(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return []
        if isinstance(raw, dict):
            raw = raw.get("entries", [])
        if not isinstance(raw, list):
            return []
        entries: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            entries.append({
                "id": str(item.get("id") or uuid.uuid4().hex[:12]),
                "title": str(item.get("title") or "").strip()[:MAX_TITLE],
                "focus": str(item.get("focus") or "").strip()[:MAX_FOCUS],
                "content": content[:MAX_CONTENT],
                "created_at": str(item.get("created_at") or ""),
                "updated_at": str(item.get("updated_at") or ""),
            })
        return entries

    def _write_unlocked(self, entries: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        payload = json.dumps({"schema_version": 1, "entries": entries}, ensure_ascii=False, indent=2)
        try:
            temporary.write_text(payload + "\n", encoding="utf-8")
            os.replace(temporary, self.path)
        finally:
            try:
                if temporary.exists():
                    temporary.unlink()
            except OSError:
                pass

    @staticmethod
    def _clean_fields(title: str, focus: str, content: str) -> tuple[str, str, str]:
        clean_content = str(content or "").strip()
        if not clean_content:
            raise ValueError("知识点内容不能为空")
        return (
            str(title or "").strip()[:MAX_TITLE],
            str(focus or "").strip()[:MAX_FOCUS],
            clean_content[:MAX_CONTENT],
        )

    # ---------- 增删改查 ----------
    def list_entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(entry) for entry in self._read_unlocked()]

    def count(self) -> int:
        with self._lock:
            return len(self._read_unlocked())

    def add_entry(self, title: str = "", focus: str = "", content: str = "") -> dict[str, Any]:
        clean_title, clean_focus, clean_content = self._clean_fields(title, focus, content)
        with self._lock:
            entries = self._read_unlocked()
            if len(entries) >= MAX_ENTRIES:
                raise ValueError(f"知识库最多保存 {MAX_ENTRIES} 条知识点")
            now = _now_iso()
            entry = {
                "id": uuid.uuid4().hex[:12],
                "title": clean_title or clean_content.split("\n", 1)[0][:40],
                "focus": clean_focus,
                "content": clean_content,
                "created_at": now,
                "updated_at": now,
            }
            entries.insert(0, entry)
            self._write_unlocked(entries)
            return dict(entry)

    def update_entry(
        self,
        entry_id: str,
        *,
        title: str | None = None,
        focus: str | None = None,
        content: str | None = None,
    ) -> dict[str, Any]:
        key = str(entry_id or "").strip()
        with self._lock:
            entries = self._read_unlocked()
            for index, entry in enumerate(entries):
                if entry["id"] != key:
                    continue
                new_title = entry["title"] if title is None else title
                new_focus = entry["focus"] if focus is None else focus
                new_content = entry["content"] if content is None else content
                clean_title, clean_focus, clean_content = self._clean_fields(
                    new_title, new_focus, new_content,
                )
                entry.update({
                    "title": clean_title or clean_content.split("\n", 1)[0][:40],
                    "focus": clean_focus,
                    "content": clean_content,
                    "updated_at": _now_iso(),
                })
                entries[index] = entry
                self._write_unlocked(entries)
                return dict(entry)
            raise KeyError("知识点不存在")

    def delete_entry(self, entry_id: str) -> None:
        key = str(entry_id or "").strip()
        with self._lock:
            entries = self._read_unlocked()
            kept = [entry for entry in entries if entry["id"] != key]
            if len(kept) == len(entries):
                raise KeyError("知识点不存在")
            self._write_unlocked(kept)

    def _add_sections(self, sections: list[tuple[str, str]], focus: str) -> list[dict[str, Any]]:
        if not sections:
            raise ValueError("没有可导入的知识点内容")
        clean_focus = str(focus or "").strip()[:MAX_FOCUS]
        with self._lock:
            entries = self._read_unlocked()
            if len(entries) + len(sections) > MAX_ENTRIES:
                raise ValueError(f"知识库最多保存 {MAX_ENTRIES} 条知识点，当前剩余 {max(0, MAX_ENTRIES - len(entries))} 条")
            added: list[dict[str, Any]] = []
            now = _now_iso()
            for title, body in sections:
                entry = {
                    "id": uuid.uuid4().hex[:12],
                    "title": title or body.split("\n", 1)[0][:40],
                    "focus": clean_focus,
                    "content": body,
                    "created_at": now,
                    "updated_at": now,
                }
                added.append(entry)
            entries = list(reversed(added)) + entries
            self._write_unlocked(entries)
            return [dict(entry) for entry in added]

    def import_content(self, filename: str, content: str, focus: str = "") -> list[dict[str, Any]]:
        raw = str(content or "")
        if len(raw) > MAX_IMPORT_TEXT:
            raise ValueError(f"导入内容过长（最多 {MAX_IMPORT_TEXT} 字）")
        cleaned = strip_contact_info(raw)
        if not cleaned:
            raise ValueError("没有可导入的知识点内容")
        return self._add_sections(split_import_text(filename, cleaned), focus)

    def import_file(self, filename: str, data: bytes, focus: str = "") -> list[dict[str, Any]]:
        """导入 TXT / MD / PDF / DOCX 文件内容并拆成知识点条目。"""
        if not data:
            raise ValueError("文件内容为空")
        text = extract_document_text(filename, data)
        cleaned = strip_contact_info(text)
        if len(cleaned) > MAX_IMPORT_TEXT:
            raise ValueError(f"文档内容过长（最多 {MAX_IMPORT_TEXT} 字）")
        if not cleaned.strip():
            raise ValueError("文档中没有提取到可用文字（扫描版 PDF 需要先做 OCR）")
        suffix = Path(filename or "").suffix.lower()
        if suffix in {".pdf", ".docx"}:
            sections = split_document_text(filename, cleaned)
        else:
            sections = split_import_text(filename, cleaned)
        return self._add_sections(sections, focus)

    # ---------- 匹配 ----------
    def match(
        self,
        query: str,
        recent_text: str = "",
        *,
        limit: int = 3,
        min_score: float = 0.08,
    ) -> list[dict[str, Any]]:
        """按问题与最近上下文匹配最相关的用户知识点（标题/侧重点加权）。"""
        entries = self.list_entries()
        if not entries or limit <= 0:
            return []
        query_text = " ".join(part for part in (query, recent_text) if part and part.strip())
        if not query_text.strip():
            return []
        query_tokens = _tokens(query_text)
        if not query_tokens:
            return []
        folded_query = query_text.casefold()
        denominator = float(min(len(query_tokens), 12))
        scored: list[tuple[float, dict[str, Any]]] = []
        for entry in entries:
            title = entry.get("title", "")
            focus = entry.get("focus", "")
            content = entry.get("content", "")
            entry_tokens = _tokens(f"{title} {focus} {content}")
            if not entry_tokens:
                continue
            overlap = len(query_tokens & entry_tokens)
            if not overlap:
                continue
            score = overlap / max(1.0, denominator)
            for field, weight in ((title, 0.38), (focus, 0.32)):
                value = str(field or "").strip()
                if not value:
                    continue
                if value.casefold() in folded_query:
                    score = max(score, overlap / max(1.0, denominator) + weight)
                    continue
                field_tokens = _tokens(value)
                if field_tokens:
                    hit_ratio = len(field_tokens & query_tokens) / len(field_tokens)
                    score = max(score, overlap / max(1.0, denominator) + weight * hit_ratio)
            if score >= min_score:
                scored.append((score, entry))
        scored.sort(key=lambda item: (-item[0], item[1].get("updated_at", "")))
        return [dict(entry) for _score, entry in scored[: max(1, min(limit, 8))]]
