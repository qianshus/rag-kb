#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文本归一化：统一处理字间距、全角半角、多余空格、同义词扩展。
用于抹平排版差异，解决"电 话"这类字间距打断关键词、全角半角不一致、
用户问法和文档用词不匹配导致的检索失败。
"""
import re
import unicodedata

# 两个汉字之间的单个/多个空格，需要去掉（排版字间距）
# 中文和英文/数字之间的空格保留，不影响语义；但中文标点前后的空格要去掉
_HAN_SPACE_RE = re.compile(r"([\u4e00-\u9fff])\s+([\u4e00-\u9fff])")
# 中文标点和数字/字母之间多余空格：如"电话 :178"→"电话:178"
_PUNCT_SPACE_RE = re.compile(r"([\u4e00-\u9fff])(\s*)([:,.!?;:\(\)\[\]])(\s*)")
# 多余空白
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
# 换行/制表符统一为单个空格
_NEWLINE_TAB_RE = re.compile(r"[\n\r\t]+")
# 全角数字/字母转半角映射
_FULLWIDTH_MAP = str.maketrans(
    "０１２３４５６７８９ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ，。！？：；（）【】「」『』・",
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ,.!?:;()[]「」『』·",
)

# 同义词扩展：query -> 同义词列表，用于关键词召回
_SYNONYMS = {
    "电话": ["手机号", "手机", "联系方式", "联系电话", "电话"],
    "邮箱": ["邮件", "电子邮箱", "email", "邮箱", "电子邮箱地址"],
    "毕业学校": ["院校", "毕业院校", "学校", "大学", "毕业学校", "就读学校", "本科院校"],
    "学校": ["院校", "大学", "学校", "毕业院校"],
    "项目经验": ["项目", "项目经历", "做过的项目", "项目经验", "开发经验"],
    "项目": ["项目经验", "项目经历", "开发项目", "做过的项目"],
    "技能": ["技术栈", "掌握技术", "技术能力", "技能", "能力"],
    "专业": ["专业背景", "所学专业", "专业"],
    "学历": ["教育背景", "学历", "毕业"],
}


def normalize_text(text: str) -> str:
    """文本归一化：抹平排版差异，不改变语义。
    1. 全角数字/字母/标点转半角
    2. 去掉两个汉字之间的多余空格（字间距），保留中英之间的空格
    3. 换行/制表符合并为单个空格
    4. 多个连续空格合并为一个
    5. 去首尾空白
    """
    if not text:
        return ""
    # Unicode标准化
    text = unicodedata.normalize("NFKC", text)
    # 全角转半角
    text = text.translate(_FULLWIDTH_MAP)
    # 反复去掉汉字间空格（"电  话"→"电话"，要循环直到没有匹配）
    while _HAN_SPACE_RE.search(text):
        text = _HAN_SPACE_RE.sub(r"\1\2", text)
    # 换行/制表符转空格
    text = _NEWLINE_TAB_RE.sub(" ", text)
    # 去掉中文标点前后多余空格
    text = _PUNCT_SPACE_RE.sub(r"\1\3", text)
    # 多空格合并
    text = _MULTI_SPACE_RE.sub(" ", text)
    return text.strip()


def expand_query(query: str) -> str:
    """查询同义词扩展：把短词扩展为同义词，提升关键词召回率。
    只加同义词，不替换原词，保证精确匹配优先级最高。
    """
    if not query:
        return ""
    query_norm = normalize_text(query)
    expanded = [query_norm]
    # 遍历同义词表，命中的就把同义词加进去
    for word, synonyms in _SYNONYMS.items():
        if word in query_norm:
            for syn in synonyms:
                if syn not in query_norm:
                    expanded.append(syn)
    return " ".join(expanded)
