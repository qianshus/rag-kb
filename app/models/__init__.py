"""ORM 模型。字段与 scripts/init_db.sql 严格一一对应，改表必同步改此层。"""
from app.models.base import Base
from app.models.chunk import Chunk
from app.models.conversation import Conversation
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.models.message import Message
from app.models.user import User

__all__ = [
    "Base",
    "User",
    "KnowledgeBase",
    "Document",
    "Chunk",
    "Conversation",
    "Message",
]
