#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全局配置中心：所有参数从环境变量 / .env 读取，无一处硬编码。"""
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ==== 应用 ====
    APP_ENV: str = "development"
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    DEBUG: bool = True

    # ==== MySQL 8.0.12 ====
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 3306
    DB_USER: str = "root"
    DB_PASSWORD: str = ""
    DB_NAME: str = "rag_kb"
    DB_CHARSET: str = "utf8mb4"
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_RECYCLE: int = 1800
    DB_POOL_PRE_PING: bool = True

    # ==== 模型下载源 ====
    # 国内直连 HuggingFace 拉 2.3GB 权重会极慢甚至超时，默认走镜像站。
    # 想用官方源就把 .env 里这行改成 HF_ENDPOINT=（留空即禁用镜像）。
    HF_ENDPOINT: str = "https://hf-mirror.com"
    # 权重缓存目录，相对路径统一按"项目根目录"解析（见下方 _anchor_relative_paths）。
    # 首次下载后 models 下会有 bge-m3（约 2.3GB），之后启动直接复用不再联网。
    HF_HOME: str = "./data/models"

    # ==== 嵌入模型：维度固定 1024，改了要重建整个索引 ====
    # 可填 HuggingFace 仓库名（联网下载），也可填本地已下载目录的绝对路径
    EMBED_MODEL_PATH: str = "BAAI/bge-m3"
    EMBED_DIM: int = 1024
    EMBED_DEVICE: str = "cuda"

    # ==== 重排模型 ====
    RERANK_MODEL_PATH: str = "BAAI/bge-reranker-base"
    RERANK_ENABLED: bool = True

    # ==== FAISS ====
    FAISS_INDEX_PATH: str = "./data/faiss_index.bin"
    FAISS_INDEX_TYPE: str = "flat"   # flat / hnsw / ivf
    FAISS_TOP_K: int = 20

    # ==== 大模型 ====
    LLM_PROVIDER: str = "mock"        # mock / openai_compat / local
    LLM_TEMPERATURE: float = 0.3
    LLM_MAX_TOKENS: int = 1024
    LLM_TIMEOUT: float = 60.0
    LOCAL_MODEL_PATH: str = "Qwen/Qwen3-4B-Instruct-AWQ"
    LOCAL_MODEL_MAX_TOKENS: int = 2048
    OPENAI_API_KEY: str = ""
    OPENAI_BASE_URL: str = "https://api.deepseek.com"
    OPENAI_MODEL: str = "deepseek-v4-pro"

    # ==== 检索 ====
    RETRIEVAL_TOP_K: int = 5
    SCORE_THRESHOLD: float = 0.45     # 向量余弦相似度阈值（BGE-M3 内积，已归一化）
    # 重排阈值，比较对象是 sigmoid 后的相关性概率（0~1）。
    # 关键：bge-reranker 对"完全不相关"的输入 raw logit ≈ 0，过 sigmoid 恒等于 0.5。
    # 所以阈值必须严格大于 0.5，否则等于永不拒答——纯噪音会以 0.5 的基线分蒙混过关。
    # 作品集演示数据量小（十几条chunk），阈值 0.55 会把 0.5~0.54 的真答案过滤掉、
    # 只留下跨域"凑字"的 chunk；0.52 在"拒掉纯噪音"和"留住真答案"之间是平衡点，
    # 数据量上万级后再调回 0.55~0.6 会更稳。本阈值可被 kb.rerank_threshold 覆盖。
    RERANK_THRESHOLD: float = 0.52
    RRF_K: int = 60
    MAX_CONTEXT_CHUNKS: int = 5

    # ==== 安全 ====
    # JWT_SECRET：优先从环境变量读；未设置时启动时自动生成并持久化到
    # .env.secret 文件，避免仓库里留硬编码密钥 "change-me-in-env"。
    JWT_SECRET: str = ""
    JWT_EXPIRE_DAYS: int = 7
    # CORS 允许的来源；DEBUG 模式默认放开本地调试端口，生产必须显式配置
    CORS_ALLOW_ORIGINS: str = "http://localhost:8000,http://127.0.0.1:8000"
    # 密码强度最小长度（作品集演示默认 6，生产建议 ≥10）
    PASSWORD_MIN_LENGTH: int = 6
    # 禁止使用的弱口令（演示账号已移除，此处保留通用弱口令黑名单）
    PASSWORD_BLACKLIST: str = "admin,123456,password,qwerty,111111,admin123"

    # ==== 上传 ====
    # 原始文件目录：清空 FAISS 索引后可从这里的原文重建全部向量
    UPLOAD_DIR: str = "./data/uploads"
    MAX_UPLOAD_MB: int = 50
    ALLOWED_EXTENSIONS: str = "pdf,docx,xlsx,pptx,md,txt,html"

    # ==== 相对路径统一锚定项目根目录 ====
    # HF_HOME / UPLOAD_DIR / FAISS_INDEX_PATH 都是 "./data/..." 形式。若不处理，
    # huggingface_hub、faiss、上传逻辑都会拿它去拼"当前工作目录"，于是从
    # scripts/ 启动和从项目根启动会写到两个不同的 data/ 里：前者把 2.3GB 权重
    # 下到 scripts/data/models，后者又重下一份；网页端还会读不到 demo 刚建的索引。
    # 统一锚到 BASE_DIR，与从哪个目录执行无关。
    @field_validator("HF_HOME", "UPLOAD_DIR", "FAISS_INDEX_PATH", mode="after")
    @classmethod
    def _anchor_relative_paths(cls, value: str) -> str:
        if not value:
            return value
        path = Path(value).expanduser()
        return str(path if path.is_absolute() else (BASE_DIR / path))

    @property
    def database_url(self) -> str:
        """SQLAlchemy 连接串；密码做 URL 编码，避免 @ # / 等字符破坏连接串。"""
        from urllib.parse import quote_plus
        return (
            f"mysql+pymysql://{quote_plus(self.DB_USER)}:{quote_plus(self.DB_PASSWORD)}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}?charset={self.DB_CHARSET}"
        )

    @property
    def allowed_extension_list(self) -> List[str]:
        """
        解析允许的扩展名列表，兼容两种写法：
        1) 逗号分隔字符串（默认 / 推荐）：  ALLOWED_EXTENSIONS=pdf,docx,md,txt
        2) JSON 数组写法（容易在 .env 里随手写成这样）：  ALLOWED_EXTENSIONS=["md", "txt", "pdf", "docx"]
        两种写法最终都拆成小写无点的扩展名集合，避免误判。
        """
        import json
        raw = self.ALLOWED_EXTENSIONS.strip()
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(e).strip().lstrip(".").lower() for e in parsed if str(e).strip()]
            except json.JSONDecodeError:
                pass
        return [e.strip().lstrip(".").lower() for e in raw.split(",") if e.strip()]

    @property
    def cors_origin_list(self) -> List[str]:
        """解析 CORS 允许源：DEBUG 模式放开 "*"，否则严格按配置列表放行。"""
        if self.DEBUG:
            return ["*"]
        raw = self.CORS_ALLOW_ORIGINS.strip()
        if not raw or raw == "*":
            return ["*"]
        return [s.strip() for s in raw.split(",") if s.strip()]

    @property
    def password_blacklist(self) -> set:
        raw = self.PASSWORD_BLACKLIST.strip()
        return {s.strip().lower() for s in raw.split(",") if s.strip()}


def _ensure_jwt_secret() -> str:
    """JWT 密钥兜底策略：
    1) 环境变量已设 → 直接用；
    2) 未设但存在 .env.secret → 读文件复用（避免每次重启 token 失效）；
    3) 都没有 → 生成 64 字节随机密钥，落盘 .env.secret。
    这样既不会在仓库里留弱密钥，也能保证同一台机器重启后旧 token 仍有效。
    """
    import os
    import secrets

    env_secret = os.environ.get("JWT_SECRET", "").strip()
    if env_secret:
        return env_secret

    secret_path = BASE_DIR / ".env.secret"
    if secret_path.exists():
        try:
            saved = secret_path.read_text(encoding="utf-8").strip()
            if saved and len(saved) >= 32:
                return saved
        except OSError:
            pass

    new_secret = secrets.token_urlsafe(64)
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    secret_path.write_text(
        "# Auto-generated JWT secret. KEEP THIS FILE PRIVATE.\n"
        "# Delete this file to rotate the secret (all existing tokens will expire).\n"
        f"JWT_SECRET={new_secret}\n",
        encoding="utf-8",
    )
    try:
        os.chmod(str(secret_path), 0o600)
    except OSError:
        pass  # Windows 下 chmod 无效，忽略
    return new_secret


def _validate_required_settings(s: "Settings") -> None:
    """启动时关键配置校验：缺少必要配置直接报错，避免跑起来才发现问题。"""
    import warnings

    # 使用非 mock 的 LLM 时必须配置 API Key 或本地模型路径
    if s.LLM_PROVIDER.lower() in ("openai_compat", "openai") and not s.OPENAI_API_KEY:
        warnings.warn(
            "LLM_PROVIDER=openai_compat 但 OPENAI_API_KEY 为空，"
            "会自动降级到 mock 模式（所有问题返回预设拒答）。"
            "请在 .env 中填入 OPENAI_API_KEY=sk-xxx",
            RuntimeWarning,
            stacklevel=2,
        )
    # 数据库密码为空时提醒（本地开发可留空，生产必须设）
    if s.APP_ENV.lower() == "production" and not s.DB_PASSWORD:
        raise RuntimeError("生产环境 DB_PASSWORD 不能为空，请在 .env 中配置")
    # 维度与索引一致性：维度小于 64 大概率是配置写错
    if s.EMBED_DIM < 64 or s.EMBED_DIM > 8192:
        raise ValueError(f"EMBED_DIM={s.EMBED_DIM} 不合理（应在 64~8192 之间），请检查 .env")


@lru_cache
def get_settings() -> Settings:
    """配置单例：进程内只解析一次 .env，然后完成密钥兜底与配置校验。"""
    s = Settings()
    if not s.JWT_SECRET:
        s.JWT_SECRET = _ensure_jwt_secret()
    _validate_required_settings(s)
    return s


settings = get_settings()

# 下载源必须在 huggingface_hub 被 import 之前写进环境变量，否则读不到。
# 放在本模块末尾是刻意的：所有模块都要先 import 它，时序上必然最早。
# 用 setdefault 是为了尊重用户在系统里已显式设置过的值。
import os as _os  # noqa: E402

if settings.HF_ENDPOINT:
    _os.environ.setdefault("HF_ENDPOINT", settings.HF_ENDPOINT)
if settings.HF_HOME:
    _os.environ.setdefault("HF_HOME", settings.HF_HOME)
# Windows 未开开发者模式 / 非管理员时，huggingface_hub 无法用符号链接缓存，
# 会连打两条 UserWarning。只是多占一点磁盘，不影响下载与运行，这里默认静音，
# 免得被误当成报错。想重新看到提示就把这行删掉。
_os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
