#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MySQL 连接与会话管理（SQLAlchemy 2.x）。"""
from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""
    pass


# TODO: 确认这里是进程内唯一的 engine；pool_pre_ping 防止空闲连接被 MySQL 掐断
engine = create_engine(
    settings.database_url,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_recycle=settings.DB_POOL_RECYCLE,
    pool_pre_ping=settings.DB_POOL_PRE_PING,
    echo=False,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖注入用的会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """脚本 / 后台任务用的会话上下文，自动提交或回滚。"""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db() -> None:
    """初始化数据库表结构（幂等）。

    脚本 / 后台任务启动时调用：如果表不存在则创建；已存在则保持不动。
    注意：这里只做『兜底建表』，生产仍以 scripts/init_db.sql 为准——SQL
    脚本会建 ngram 全文索引等 create_all() 覆盖不到的东西。
    """
    # 必须显式导入全部模型，让其注册到 Base.metadata，create_all() 才会知道它们。
    # 放在函数内部导入是为了规避 db.py ↔ models/base.py 之间的循环依赖。
    from app import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _bootstrap_admin_user()


def _bootstrap_admin_user() -> None:
    """首次启动时自动创建 admin 账号：
    - 已有 admin 账号（用户自己创建或从旧 init_db.sql 导入）→ 不动；
    - 不存在 → 生成 12 位随机强密码，落盘到 .env.admin_credentials，
      并打印到启动日志，避免源码里硬编码弱口令 "admin123"。
    """
    import logging
    import secrets
    from app.core.security import hash_password
    from app.models.user import User

    logger = logging.getLogger(__name__)
    with session_scope() as db:
        existing = db.scalar(
            __import__("sqlalchemy").select(User).where(User.username == "admin")
        )
        if existing is not None:
            return

        # 生成 12 位字母数字混合强密码
        alphabet = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        password = "".join(secrets.choice(alphabet) for _ in range(12))
        admin = User(
            username="admin",
            password_hash=hash_password(password),
            nickname="系统管理员",
            status=1,
        )
        db.add(admin)
        db.flush()

        # 把凭据落盘，方便用户第一次登录查看
        from app.core.config import BASE_DIR
        cred_path = BASE_DIR / ".env.admin_credentials"
        cred_path.write_text(
            "# 首次启动自动生成的管理员账号（仅生成一次）\n"
            f"username=admin\npassword={password}\n"
            "# 登录后建议立即在账号设置中修改密码；修改后可删除本文件。\n",
            encoding="utf-8",
        )
        try:
            import os
            os.chmod(str(cred_path), 0o600)
        except OSError:
            pass
        logger.warning(
            "首次启动自动创建管理员账号：用户名 admin / 密码 %s "
            "（已写入 .env.admin_credentials，请妥善保存后删除该文件）",
            password,
        )
