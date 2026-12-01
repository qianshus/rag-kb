"""大模型接入：本地模型与 OpenAI 兼容协议双实现，工厂统一出口。"""
import logging
from typing import Optional

from app.core.config import settings
from app.services.llm.base import BaseLLMModule
from app.services.llm.mock_llm import MockLLM

logger = logging.getLogger(__name__)

_llm_instance: Optional[BaseLLMModule] = None


def _fallback(reason: str, exc: Exception) -> BaseLLMModule:
    """回退到离线 Mock，但必须把原因说清楚。

    这里以前用裸 print，且把 ImportError 一并吞掉，结果是"「.env 配了 DeepSeek、
    实际却在跑 Mock」这种状态完全没有提示"——日志里的 `No module named 'requests'`
    就是这么被藏住的。依赖缺失属于环境没装好，不是运行时偶发故障，必须显眼报出来。
    """
    logger.error("大模型通道降级为离线 Mock：%s（%s）", reason, exc)
    print(
        f"[LLM] {reason}({exc})，已回退 Mock 离线模式；"
        f"请补装依赖或检查 .env 配置后重启"
    )
    return MockLLM()


def get_llm() -> BaseLLMModule:
    """进程内单例，首次调用才实例化。兼容 LLM_PROVIDER / AI_DEFAULT_PROVIDER 两种字段。"""
    global _llm_instance
    if _llm_instance is not None:
        return _llm_instance

    provider_raw = getattr(settings, "LLM_PROVIDER", None) or getattr(
        settings, "AI_DEFAULT_PROVIDER", "mock"
    )
    provider = str(provider_raw).lower()

    if provider in ("openai", "openai_compat"):
        try:
            from app.services.llm.openai_compat import OpenAICompatLLM

            _llm_instance = OpenAICompatLLM()
            logger.info("已加载 OpenAI 兼容通道：model=%s", _llm_instance.model)
        except ImportError as exc:
            _llm_instance = _fallback("OpenAI 兼容通道缺少依赖", exc)
        except Exception as exc:                     # noqa: BLE001
            _llm_instance = _fallback("OpenAI 兼容通道初始化失败", exc)
    elif provider in ("qwen", "local"):
        try:
            from app.services.llm.qwen_local import QwenLocalLLM

            _llm_instance = QwenLocalLLM()
            logger.info("已加载本地 Qwen 通道")
        except ImportError as exc:
            _llm_instance = _fallback("本地 Qwen 通道缺少依赖", exc)
        except Exception as exc:                     # noqa: BLE001
            _llm_instance = _fallback("本地 Qwen 通道初始化失败", exc)
    else:
        logger.info("未配置有效模型提供商(%r)，使用 Mock 离线模式", provider_raw)
        _llm_instance = MockLLM()

    return _llm_instance


__all__ = ["get_llm", "BaseLLMModule"]
