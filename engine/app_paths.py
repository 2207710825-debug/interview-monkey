"""应用目录定位：录音、逐字稿等本机文件默认放在程序所在目录下。

- 源码运行时：项目根目录（含 面试猴.py 的目录）
- 打包运行（PyInstaller 单文件）时：exe 所在目录

测试或高级用法仍可用环境变量 MH_RECORDINGS_DIR / MH_EXPORT_DIR 覆盖。
"""
from __future__ import annotations

import sys
from pathlib import Path


def app_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]
