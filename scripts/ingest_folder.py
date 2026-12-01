#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量导入一个目录下的所有文档。

用法：python scripts/ingest_folder.py <kb_id> <folder>
"""
import sys


def main(kb_id: int, folder: str) -> None:
    """遍历目录 → 逐份走入库链路 → 打印进度。

    提示：批量导入前先确认 MySQL 的 max_allowed_packet 足够大，
         否则单个大分块插入会失败。
    """
    raise NotImplementedError


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("用法：python scripts/ingest_folder.py <kb_id> <folder>")
    main(int(sys.argv[1]), sys.argv[2])
