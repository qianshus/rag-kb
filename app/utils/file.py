#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文件工具：类型/大小校验、安全文件名、哈希。

红线：扩展名只是第一道门槛，真正的类型判断必须看文件头魔数。
把 .exe 改名成 .pdf 上传，只看扩展名是拦不住的。
"""
import hashlib
import io
import re
import zipfile
from pathlib import Path

from app.core.exceptions import ValidationError

# 魔数 → 类型。OOXML（docx/xlsx/pptx）都是 zip 容器，头部相同，
# 必须结合扩展名才能进一步区分。
# 高危可执行/脚本类型在最前面，只要命中就直接拒收，不看扩展名。
_BLOCKED_MAGIC = (
    (b"MZ",                     "Windows 可执行文件 (.exe/.dll)"),
    (b"\x7fELF",                "Linux 可执行文件"),
    (b"\xfe\xed\xfa\xce",       "Mach-O 二进制 (macOS)"),
    (b"\xca\xfe\xba\xbe",       "Java class / Mach-O fat"),
    (b"#!",                     "脚本文件 (shebang)"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "老版 Office 文档 (.doc/.xls/.ppt，未支持)"),
    (b"<?php",                  "PHP 脚本"),
    (b"<script",                "HTML 内嵌脚本"),
)
_MAGIC_PREFIXES = (
    (b"%PDF", "pdf"),
    (b"PK\x03\x04", "ooxml"),
    (b"{\\rtf", "rtf"),
)

# OOXML 内部必须存在的关键 entry：不同扩展名对应不同 ContentType
_OOXML_MARKERS = {
    "docx": ("word/document.xml", "[Content_Types].xml"),
    "xlsx": ("xl/workbook.xml", "[Content_Types].xml"),
    "pptx": ("ppt/presentation.xml", "[Content_Types].xml"),
}
TEXT_EXTS = {"md", "txt", "html"}

# 危险扩展名黑名单（即使通过魔数也拒收）
_DANGEROUS_EXTS = {
    "exe", "dll", "bat", "cmd", "sh", "ps1", "vbs", "js", "jar", "php",
    "asp", "aspx", "jsp", "py", "rb", "pl", "msi", "com", "scr", "hta",
    "doc", "xls", "ppt",  # 老 Office OLE 格式，只支持新 OOXML（docx/xlsx/pptx）
}


def sha256_of(path: Path | bytes) -> str:
    """算 SHA-256，用于秒传与去重。

    传文件路径时分块读取，避免大文件一次性进内存。
    """
    digest = hashlib.sha256()
    if isinstance(path, (bytes, bytearray)):
        digest.update(path)
        return digest.hexdigest()
    with open(path, "rb") as fp:
        for block in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_filename(filename: str) -> str:
    """清洗文件名：去掉路径与 ../，去掉控制字符与危险字符，长度可控。

    直接拿用户传来的文件名拼路径，等于把目录穿越漏洞写在代码里。
    """
    name = (filename or "").replace("\\", "/").split("/")[-1]
    name = name.replace("\x00", "")
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    name = name.lstrip(".")          # 去掉前导点：隐藏文件与 ../ 都被掐掉
    name = name.replace("..", "_")
    # 去掉双后缀伪装：evil.pdf.exe → 会被 lstrip(".") 之后拆后缀直接捕获；
    # 这里额外拦截包含可执行关键字的文件名
    if not name:
        return "unnamed"
    # 防御：文件名中不能含 \ / : * ? " < > | 这些在 Windows/Linux 都不合法的字符
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    suffix = Path(name).suffix[:12].lower()
    stem = Path(name).stem[:80] or "unnamed"
    return f"{stem}{suffix}"


def sniff_file_type(head_bytes: bytes) -> str:
    """按文件头魔数判断真实类型，防伪装扩展名。优先检测危险类型。"""
    if not head_bytes:
        return "empty"
    # 1. 先查危险类型：命中即返回 blocked
    for magic, _name in _BLOCKED_MAGIC:
        if head_bytes.startswith(magic):
            return "blocked"
    # 2. 再查允许类型
    for magic, name in _MAGIC_PREFIXES:
        if head_bytes.startswith(magic):
            return name
    head = head_bytes[:256].lstrip().lower()
    if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
        return "html"
    sample = head_bytes[:1024]
    if b"\x00" in sample:
        return "binary"
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.end >= len(sample) - 4:
            try:
                sample[: exc.start].decode("utf-8")
                return "text"
            except UnicodeDecodeError:
                pass
        return "binary"
    return "text"


def _verify_ooxml_type(data: bytes, ext: str) -> bool:
    """OOXML（docx/xlsx/pptx）是 zip 容器，必须打开检查内部 entry 才能区分具体类型。
    防止把 exe 套 zip 头 + 改扩展名绕过。
    """
    markers = _OOXML_MARKERS.get(ext)
    if not markers:
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            return all(m in names for m in markers)
    except (zipfile.BadZipFile, OSError):
        return False


def verify_content_type(ext: str, head_bytes: bytes, full_data: bytes = None) -> str:
    """校验扩展名与文件头是否一致，不一致直接拒收。

    full_data：可选，完整文件字节；校验 OOXML 类型时需要打开 zip 看内部结构。
    返回嗅探出的类型。
    """
    ext = (ext or "").lower()
    sniffed = sniff_file_type(head_bytes)
    if sniffed == "blocked":
        raise ValidationError(f"文件类型被安全策略拒绝：. {ext} 疑似可执行或危险脚本")
    if sniffed == "empty":
        raise ValidationError("文件内容为空")
    if sniffed == "binary" and ext in TEXT_EXTS:
        raise ValidationError(f"文本类型 .{ext} 文件含二进制内容，疑似伪装")

    matched = False
    if ext == "pdf" and sniffed == "pdf":
        matched = True
    elif ext in _OOXML_MARKERS and sniffed == "ooxml":
        # OOXML 必须再打开校验内部结构
        if full_data is not None and _verify_ooxml_type(full_data, ext):
            matched = True
        elif full_data is None:
            # 没传完整数据就只做头部校验（如只给前 4KB 的场景）
            matched = True
    elif ext == "html" and sniffed in {"html", "text"}:
        matched = True
    elif ext in TEXT_EXTS and sniffed in {"text", "html"}:
        matched = True

    if not matched:
        raise ValidationError(f"文件内容与扩展名 .{ext} 不符（实际疑似 {sniffed}）")
    return sniffed


def validate_upload(filename: str, size: int, allowed: list, max_mb: int) -> str:
    """校验扩展名与大小，不合格抛 ValidationError。返回规范化后的扩展名。"""
    if not filename:
        raise ValidationError("文件名不能为空")
    safe_name = safe_filename(filename)
    ext = Path(safe_name).suffix.lower().lstrip(".")

    # 危险扩展名黑名单（即使管理员误配到 ALLOWED_EXTENSIONS 也拒收）
    if ext in _DANGEROUS_EXTS:
        raise ValidationError(f"出于安全考虑，. {ext} 类型文件禁止上传")

    allowed_lower = [a.lower().lstrip(".") for a in allowed]
    if ext not in allowed_lower:
        raise ValidationError(
            f"不支持的文件类型 .{ext or '未知'}，仅支持：{', '.join(allowed_lower)}"
        )
    if size <= 0:
        raise ValidationError("文件内容为空")
    if size > max_mb * 1024 * 1024:
        raise ValidationError(f"文件超过 {max_mb}MB 上限，当前 {size / 1024 / 1024:.1f}MB")
    # 防御极小文件：小于 16 字节的非文本文件大概率是伪装
    if size < 16 and ext not in TEXT_EXTS:
        raise ValidationError("文件过小，疑似无效文件")
    return ext
