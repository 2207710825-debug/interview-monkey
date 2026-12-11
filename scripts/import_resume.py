# -*- coding: utf-8 -*-
"""把个人简历 DOCX 导入本机知识库，并生成一份简短的候选人背景。

输出只写本机：
    %APPDATA%\\InterviewMonkey\\knowledge\\resume.jsonl
    %APPDATA%\\InterviewMonkey\\knowledge\\resume_profile.md
    %APPDATA%\\InterviewMonkey\\knowledge\\resume_import.json

不复制原始 DOCX，不写入项目仓库，也不打包进 exe。
联系方式（电话/邮箱/年龄/籍贯/政治面貌）不会写入索引或背景摘要。

用法：
    python scripts/import_resume.py "E:\\简历\\xxx.docx"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

DEFAULT_RESUME = Path(r"E:\简历\视觉算法工程师简历.docx")
SOURCE_NAME = "个人简历/视觉算法工程师简历.docx"
SECTION_HEADINGS = ("教育背景", "专业技能", "项目经历", "项目经历（续）", "科研成果", "自我评价")

_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
_CONTACT = re.compile(
    r"1[3-9]\d{9}|[\w.+-]+@[\w.-]+\.\w+|电\s*话|邮\s*箱|年\s*龄|籍\s*贯|政治面貌",
    re.I,
)


def appdata_knowledge_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".config"
    directory = base / "InterviewMonkey" / "knowledge"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _paragraph_text(paragraph) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "t" and node.text:
            parts.append(node.text)
        elif tag == "tab":
            parts.append("\t")
        elif tag == "br":
            parts.append("\n")
    return "".join(parts).strip()


def extract_docx_lines(path: Path) -> list[str]:
    with ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    body = root.find("w:body", _NS)
    if body is None:
        return []
    lines: list[str] = []
    for child in body:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = _paragraph_text(child)
            if text:
                lines.append(text)
        elif tag == "tbl":
            for row in child.findall("w:tr", _NS):
                cells = []
                for cell in row.findall("w:tc", _NS):
                    cell_text = "\n".join(
                        text for para in cell.findall("w:p", _NS)
                        if (text := _paragraph_text(para))
                    )
                    cells.append(cell_text)
                if any(cells):
                    lines.append(" | ".join(cells))
    return lines


def _clean_lines(lines: list[str]) -> list[str]:
    cleaned: list[str] = []
    for index, line in enumerate(lines):
        value = line.strip()
        if not value:
            continue
        if _CONTACT.search(value):
            continue
        # 顶部姓名行（很短且不是标题）不进入索引。
        if index < 2 and len(value) <= 6 and not value.startswith("▍"):
            continue
        cleaned.append(value)
    return cleaned


def _section_of(line: str) -> str:
    if not line.startswith("▍"):
        return ""
    name = line[1:].strip().split("　", 1)[0].strip()
    return name


def _chunks(lines: list[str]) -> list[dict]:
    chunks: list[dict] = []
    section = ""
    buffer: list[str] = []
    skill_title = ""
    project_header = ""

    def add(section_name: str, title: str, body: str, kind: str) -> None:
        body = body.strip()
        if not body:
            return
        text = f"[简历] {title}\n{body}" if title else f"[简历] {body}"
        digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
        chunks.append({
            "id": f"resume-{digest}",
            "text": text,
            "source": SOURCE_NAME,
            "section": f"{section_name} > {title}".strip(" >"),
            "metadata": {"category": "resume", "provider": "resume", "kind": kind},
        })

    def flush() -> None:
        nonlocal buffer, skill_title, project_header
        if not buffer:
            return
        body = "\n".join(buffer).strip()
        if section == "项目经历" and project_header:
            add(section, project_header, body, "project")
        elif section == "专业技能" and skill_title:
            add(section, skill_title, body, "skill")
        else:
            add(section or "简历", "", body, "section")
        buffer = []

    for line in lines:
        heading = _section_of(line)
        if heading in SECTION_HEADINGS:
            flush()
            section = "项目经历" if heading == "项目经历（续）" else heading
            skill_title = ""
            project_header = ""
            continue
        if not section:
            continue
        if section == "项目经历":
            if "｜" in line:
                flush()
                project_header = line.strip()
                continue
        elif section == "专业技能":
            if not line.startswith("•") and not line.startswith("-"):
                flush()
                skill_title = line.strip()
                continue
        buffer.append(line)
    flush()
    return chunks


def _profile(chunks: list[dict]) -> str:
    projects = [
        chunk["section"].split(" > ", 1)[-1]
        for chunk in chunks
        if chunk["metadata"].get("kind") == "project"
    ]
    lines = [
        "# 候选人简历背景（仅用于回答个性化，不含联系方式）",
        "",
        "视觉算法工程师，机械工程硕士；目标方向为深度学习/视觉算法。",
        "核心能力：2D/3D 视觉、相机标定、点云处理、YOLO 检测/分割/跟踪、",
        "Transformer/多模态、模型量化与边缘端部署（ONNX/TensorRT/RKNN）。",
        "熟悉 Python/C++、PyTorch、OpenCV、PCL、SQLite/Streamlit。",
        "",
        "代表项目：",
    ]
    lines.extend(f"- {name}" for name in projects)
    lines += [
        "",
        "回答时如果问题涉及项目、经历或技能，可以自然引用一个最相关的真实项目作例子；",
        "不要主动背诵简历，不要编造简历外的经历，不要输出联系方式。",
    ]
    return "\n".join(lines).strip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="导入个人简历到本机知识库")
    parser.add_argument("docx", nargs="?", default=str(DEFAULT_RESUME))
    parser.add_argument("--output-dir", default="")
    args = parser.parse_args()

    source = Path(args.docx).expanduser()
    if not source.is_file():
        raise SystemExit(f"找不到简历文件：{source}")
    output_dir = Path(args.output_dir).expanduser() if args.output_dir else appdata_knowledge_dir()
    output_dir.mkdir(parents=True, exist_ok=True)

    lines = _clean_lines(extract_docx_lines(source))
    chunks = _chunks(lines)
    if not chunks:
        raise SystemExit("没有从简历中解析出可索引内容")
    profile = _profile(chunks)

    jsonl_path = output_dir / "resume.jsonl"
    with jsonl_path.open("w", encoding="utf-8", newline="\n") as handle:
        for chunk in chunks:
            handle.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    (output_dir / "resume_profile.md").write_text(profile, encoding="utf-8")
    manifest = {
        "source": str(source),
        "source_name": SOURCE_NAME,
        "imported_at": datetime.now(timezone.utc).isoformat(),
        "chunks": len(chunks),
        "projects": sum(1 for chunk in chunks if chunk["metadata"].get("kind") == "project"),
        "contains_contact_info": False,
    }
    (output_dir / "resume_import.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"OK 已导入 {len(chunks)} 个简历片段")
    print(f"   {jsonl_path}")
    print(f"   {output_dir / 'resume_profile.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
