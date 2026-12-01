#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一文本归一化：入库与检索两端共用，抹平格式差异。

解决的核心问题（真实踩过的坑）：
    Word / PDF 表格排版时为对齐列宽，会给"电 话""邮 箱"这类短词插入空格，
    解析出来是"电 话 183xxxx""邮 箱 a@b.com"。这种文本：
      - 关键词路：连续词被打断，MATCH 命中不了"电话""邮箱"，召回 0 条；
      - 向量路：多余空格让语义相似度被拉低，卡在阈值之下被过滤；
    结果就是"文档里明明写着，系统却拒答"。

归一化只做"抹平噪声"，绝不改变语义，也**不动换行**——Markdown 标题、列表、
代码块全靠换行撑结构，压平就彻底看不出层级了。
"""
import re

# 零宽字符（复制粘贴 / 网页抓取常带）
_ZERO_WIDTH = "\u200b\u200c\u200d\ufeff\u2060"
# 两个中文汉字之间夹的空格（含全角空格）→ 去掉。这不会误伤"Python 后端"这种
# 中英之间的正常空格，因为正则两边都要求是汉字。
_CN_SPACE_RE = re.compile(r"([\u4e00-\u9fa5])[ \t\u3000]+([\u4e00-\u9fa5])")
# 行内连续空白（不含换行）
_INLINE_WS_RE = re.compile(r"[ \t\u3000\x0b\x0c\r]+")


# 常见同义词映射，用于查询扩展：用户口语化问法 → 文档里的正式用词
SYNONYM_MAP = {
    "电话": ["手机号", "手机号码", "联系方式", "联络方式", "电话号", "联系电话", "电话是多少"],
    "邮箱": ["电子邮件", "电邮", "邮件", "电子邮箱", "email", "E-mail"],
    "学校": ["院校", "大学", "毕业院校", "就读学校", "母校"],
    "专业": ["所学专业", "专业方向"],
    "技能": ["技术栈", "会什么", "掌握什么", "技术能力", "会的技术"],
    "项目": ["做过什么", "作品", "项目经验", "开发经验", "做过的项目"],
    "课程": ["科目", "主修课程", "学过什么", "上过的课", "学了什么"],
    "数据库": ["DB", "数据存储", "用的数据库"],
    "框架": ["开发框架", "用的框架"],
    "实习": ["工作经验", "工作经历", "实习经历"],
    "证书": ["认证", "资质", "资格证书", "考的证"],
    "毕业": ["毕业时间", "什么时候毕业"],
}


def normalize_text(text: str) -> str:
    """文本归一化：入库与查询都走这一遍。

    1. 去除零宽字符
    2. 去掉两个中文汉字之间的空格（解决"电 话"→"电话"）
    3. 合并行内连续空格（保留换行）
    4. 去行尾空白、去首尾空白
    """
    if not text:
        return ""

    text = "".join(ch for ch in text if ch not in _ZERO_WIDTH)

    # 中文之间的空格，多轮替换以处理"电  话  号"这种连续多段
    for _ in range(3):
        new_text = _CN_SPACE_RE.sub(r"\1\2", text)
        if new_text == text:
            break
        text = new_text

    # 行内连续空白 → 单个空格；换行保持不变
    text = _INLINE_WS_RE.sub(" ", text)
    # 去每行行尾空白
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return text.strip()


def expand_query(query: str) -> str:
    """查询扩展：把口语化 / 同义词问法扩展成"原始问法 + 同义词"，提升召回。

    例："他手机号是多少" → "他手机号是多少 电话 手机号码 联系方式 ..."
    关键词路是字面匹配，用户说"手机号"、文档写"电话"时命中不了；
    补上同义词后就能命中。

    注意：只在 query 里真的出现了某个 core_word 或其同义词时才扩展，不凭空
    加词——否则无关问题会被硬塞进领域词，把噪音召回来、破坏拒答。
    """
    query_norm = normalize_text(query)
    if not query_norm:
        return ""

    expanded = [query_norm]
    for core_word, synonyms in SYNONYM_MAP.items():
        hit = core_word in query_norm or any(syn in query_norm for syn in synonyms)
        if hit:
            expanded.append(core_word)
            expanded.extend(synonyms)

    # 去重且保持顺序
    return " ".join(list(dict.fromkeys(expanded)))
