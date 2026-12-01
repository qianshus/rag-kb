#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档解析：PDF / Word / Excel / PPT / Markdown / TXT / HTML → 纯文本。

统一返回 (全文, blocks)：
  blocks = [{"page_no": int, "section_path": str, "text": str}, ...]

为什么按块返回而不是只给一整段文本：页码与章节路径是引用溯源的基础，
必须在解析阶段就把它们"挂"在对应的文字上。等拼成一大段再靠字符偏移量
反查页码，会因清洗改变长度而全盘错位，且极难排查。
"""
import html as html_lib
import re
from pathlib import Path
from typing import Dict, List, Tuple

from app.core.exceptions import ValidationError
from app.utils.text import strip_urls

Block = Dict[str, object]

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_BR_RE = re.compile(r"<\s*br\s*/?\s*>", re.IGNORECASE)
_BLOCK_TAG_RE = re.compile(r"</\s*(p|div|li|tr|h[1-6]|section|article)\s*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


def _block(page_no: int = 0, section_path: str = "", text: str = "") -> Block:
    return {"page_no": page_no, "section_path": section_path, "text": text}


def _read_text_safely(path: Path) -> str:
    """按 utf-8 → utf-8-sig → gbk 依次尝试解码，最后兜底忽略坏字节。

    国内来源的文档 gbk 编码很常见，只按 utf-8 读会直接抛错。
    """
    raw = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def _strip_html(raw: str) -> str:
    """HTML → 纯文本：先摘掉 script/style，再把块级标签换成换行。"""
    text = _SCRIPT_STYLE_RE.sub(" ", raw or "")
    text = _BR_RE.sub("\n", text)
    text = _BLOCK_TAG_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = html_lib.unescape(text)
    return re.sub(r"[ \t]+", " ", text)


def parse(file_path: Path, file_type: str) -> Tuple[str, List[Block]]:
    """按类型分发到具体解析器。"""
    path = Path(file_path)
    if not path.exists():
        raise ValidationError(f"文件不存在：{path}")

    ext = (file_type or path.suffix.lstrip(".")).lower().lstrip(".")
    handlers = {
        "pdf": _parse_pdf,
        "docx": _parse_docx,
        "xlsx": _parse_xlsx,
        "pptx": _parse_pptx,
        "md": _parse_text,
        "txt": _parse_text,
        "html": _parse_text,
    }
    handler = handlers.get(ext)
    if handler is None:
        raise ValidationError(f"暂不支持的解析类型：{ext}")

    blocks = [b for b in handler(path) if str(b.get("text") or "").strip()]
    full_text = "\n\n".join(str(b["text"]) for b in blocks)
    return full_text, blocks


def _parse_pdf(path: Path) -> List[Block]:
    """用 pypdf 逐页提取文本，每页一个块，页码即真实页号。"""
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover
        raise ValidationError("缺少 pypdf，请执行 pip install pypdf") from exc

    reader = PdfReader(str(path))
    blocks: List[Block] = []
    for page_no, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:
            # 单页提取失败不该拖垮整份文档，留空并继续
            text = ""
        blocks.append(_block(page_no=page_no, text=text))
    return blocks


def _heading_level(style_name: str) -> int:
    """从样式名推断标题层级，兼容中英文 Word 模板。"""
    matched = re.search(r"heading\s*(\d+)", style_name or "", re.IGNORECASE)
    if matched:
        return int(matched.group(1))
    matched = re.search(r"标题\s*(\d+)", style_name or "")
    if matched:
        return int(matched.group(1))
    if (style_name or "").strip().lower() in {"title", "标题"}:
        return 1
    return 0


def _is_heading_text(text: str, runs) -> int:
    """兼容没有用标题样式、但整段加粗且短的手写标题。
    Word里很多人习惯直接加粗当标题，没套Heading样式，按样式识别会漏掉。
    返回 0=非标题；否则返回层级(手写标题一律返回2)。
    """
    text = (text or "").strip()
    if not text or len(text) > 30:
        return 0
    if text.endswith(("。", "，", "；", "：", ":", "！", "？")):
        return 0
    # 整段都加粗才判为标题
    bold_count = 0
    run_count = 0
    for r in runs:
        rt = (r.text or "").strip()
        if not rt:
            continue
        run_count += 1
        if r.bold:
            bold_count += 1
    if run_count > 0 and bold_count == run_count:
        return 2
    return 0


def _parse_docx(path: Path) -> List[Block]:
    """按 body 元素真实出现顺序遍历段落与表格，表格回归所属标题下。
    老写法先 paragraphs 再 tables 会把所有表格甩到文档末尾，导致项目经验、
    个人信息这类表格内容与标题完全分离，检索命中不到；这里用 iter_inner()
    按文档实际排版顺序交替处理段落与表格。
    """
    try:
        from docx import Document as DocxDocument
        from docx.oxml.ns import qn
    except ImportError as exc:  # pragma: no cover
        raise ValidationError("缺少 python-docx，请执行 pip install python-docx") from exc

    document = DocxDocument(str(path))
    blocks: List[Block] = []
    stack: List[str] = []

    def current_path() -> str:
        return " > ".join(stack)

    # 按body元素真实顺序遍历
    body = document.element.body
    for child in body.iterchildren():
        tag = child.tag.split('}')[-1] if '}' in child.tag else child.tag

        if tag == 'p':
            # 找对应的Paragraph对象
            para = None
            for p in document.paragraphs:
                if p._element is child:
                    para = p
                    break
            if para is None:
                continue
            text = (para.text or "").strip()
            if not text:
                continue
            # 先按样式识别标题，再按加粗兜底识别手写标题
            style_name = para.style.name if para.style is not None else ""
            level = _heading_level(style_name)
            if level == 0:
                level = _is_heading_text(text, para.runs)
            if level:
                stack = stack[: level - 1]
                stack.append(text)
            blocks.append(_block(section_path=current_path(), text=text))

        elif tag == 'tbl':
            # 找对应的Table对象
            table = None
            for t in document.tables:
                if t._element is child:
                    table = t
                    break
            if table is None:
                continue
            rows = []
            for row in table.rows:
                cells = [(cell.text or "").strip().replace("\n", " ") for cell in row.cells]
                # 去重：docx合并单元格会重复返回同一个cell，这里去重
                seen = set()
                unique_cells = []
                for c in cells:
                    if c and c not in seen:
                        seen.add(c)
                        unique_cells.append(c)
                if unique_cells:
                    rows.append(" | ".join(unique_cells))
            if rows:
                section = current_path() or "表格"
                blocks.append(_block(section_path=section, text="\n".join(rows)))
    return blocks


def _parse_xlsx(path: Path) -> List[Block]:
    """每个工作表一个块，数据行转成"列名: 值"的句子，便于语义检索。

    直接把表格塞成"a | b | c"的裸行，向量很难理解列的含义；
    补上列名后，"安装步骤: 3"这类行才能被问题命中。
    """
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover
        raise ValidationError("缺少 openpyxl，请执行 pip install openpyxl") from exc

    workbook = load_workbook(str(path), read_only=True, data_only=True)
    blocks: List[Block] = []
    try:
        for sheet_index, sheet in enumerate(workbook.worksheets, start=1):
            lines: List[str] = []
            header: List[str] = []
            for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                cells = ["" if value is None else str(value).strip() for value in row]
                if not any(cells):
                    continue
                if row_index == 1:
                    header = cells
                    lines.append(" | ".join(c for c in cells if c))
                    continue
                pairs = [
                    f"{header[i]}: {cells[i]}"
                    for i in range(min(len(cells), len(header)))
                    if cells[i] and header[i]
                ]
                lines.append("；".join(pairs) if pairs else " | ".join(c for c in cells if c))
            if lines:
                title = sheet.title or f"Sheet{sheet_index}"
                blocks.append(_block(page_no=sheet_index, section_path=title, text="\n".join(lines)))
    finally:
        workbook.close()
    return blocks


def _parse_pptx(path: Path) -> List[Block]:
    """每张幻灯片一个块，页号即幻灯片序号（引用可定位到第几页）。"""
    try:
        from pptx import Presentation
    except ImportError as exc:  # pragma: no cover
        raise ValidationError("缺少 python-pptx，请执行 pip install python-pptx") from exc

    presentation = Presentation(str(path))
    blocks: List[Block] = []
    for slide_index, slide in enumerate(presentation.slides, start=1):
        lines: List[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                for para in shape.text_frame.paragraphs:
                    text = "".join(run.text for run in para.runs).strip()
                    if text:
                        lines.append(text)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                    if any(cells):
                        lines.append(" | ".join(cells))
        if lines:
            blocks.append(_block(page_no=slide_index, text="\n".join(lines)))
    return blocks


def _parse_text(path: Path) -> List[Block]:
    """Markdown / TXT / HTML 直接读，按标题与空行切块并维护 section_path。"""
    raw = _read_text_safely(path)
    if path.suffix.lower() == ".html":
        raw = _strip_html(raw)
    # 入库前剥离外网 URL：防钓鱼链接，也减少注入载荷传播面
    raw = strip_urls(raw)

    blocks: List[Block] = []
    stack: List[str] = []
    buffer: List[str] = []

    def flush() -> None:
        if buffer and any(line.strip() for line in buffer):
            blocks.append(_block(section_path=" > ".join(stack), text="\n".join(buffer)))
        buffer.clear()

    for line in raw.split("\n"):
        matched = _MD_HEADING_RE.match(line.strip()) if path.suffix.lower() != ".html" else None
        if matched:
            flush()
            level = len(matched.group(1))
            stack = stack[: level - 1]
            stack.append(matched.group(2).strip())
            blocks.append(_block(section_path=" > ".join(stack), text=line.strip()))
        elif not line.strip():
            flush()          # 空行 = 段落边界，攒成块后一起切，避免碎成单行
        else:
            buffer.append(line)
    flush()
    return blocks
