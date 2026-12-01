#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开发环境启动入口。

生产部署请用：uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4
"""
import uvicorn

from app.core.config import settings


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
    )
