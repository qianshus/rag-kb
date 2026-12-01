# RAG 知识库问答系统

基于检索增强生成（RAG）的私有知识库问答系统。上传文档即可用自然语言提问，答案附带原文出处，查不到就明确拒答。

## 技术栈

| 环节 | 选型 | 说明 |
|---|---|---|
| 对话模型 | Qwen3-4B-Instruct（本地） / DeepSeek API | 8G 显存可跑本地量化版 |
| 嵌入模型 | BGE-M3 | 输出 1024 维，语义召回 |
| 重排模型 | bge-reranker-base | 精排，提升 Top 命中 |
| 向量索引 | FAISS | Flat → HNSW 渐进升级 |
| 业务数据库 | MySQL 8.0.12 | 用户/知识库/文档/分块/会话/消息 6 张表 |
| 关键词召回 | MySQL ngram 全文索引 | 省掉 Elasticsearch |
| 后端 | FastAPI | 异步、自带接口文档 |
| 前端 | 原生 HTML/CSS/JS | 单页，无构建 |

## 架构

```
            入库链路（离线）
  上传 → 解析 → 清洗 → 分块 → 向量化 → 建索引
                                          │
  MySQL: chunks(faiss_id) ←───────────────┘   FAISS: 向量本体
                                          │
            检索链路（在线）               │
  提问 → 查询改写 → ┌ 向量召回 ─┐ → RRF 融合 → 重排 → 拼 Prompt → 生成（带引用）
                    └ 关键词召回 ┘
```

## 目录结构

```
rag-kb/
├── app/
│   ├── main.py           FastAPI 装配入口
│   ├── api/              接口层：路由、参数校验、依赖注入
│   ├── models/           ORM 模型，对应 6 张表
│   ├── schemas/          Pydantic 出入参
│   ├── services/         业务层（核心）
│   │   ├── ingest/       入库：解析→清洗→分块→向量化
│   │   ├── retrieval/    检索：双路召回→融合→重排
│   │   └── llm/          大模型调用与提示词
│   ├── core/             基础设施：DB/索引/模型单例/安全
│   └── utils/            通用工具
├── static/  templates/   前端
├── scripts/              建库、建索引、批量导入、索引迁移
├── data/                 上传文件 + 索引文件 + 模型缓存
├── eval/                 评测集与评测脚本
└── docs/                 文档
```

## 快速开始

```bash
# 1. 安装依赖
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. 配置环境变量
cp .env.example .env        # 然后填入你的 MySQL 密码、密钥等

# 3. 建库建表（MySQL 8.0.12）
mysql -u root -p --default-character-set=utf8mb4 < scripts/init_db.sql

# 4. 初始化空向量索引（验证 1024 维）
python scripts/init_faiss.py

# 5. 启动
python run.py               # 打开 http://127.0.0.1:8000
```

## 关键设计

- **MySQL 不存向量**：MySQL 只保存分块原文和 `faiss_id`，向量本体在 FAISS 索引文件里，两者靠 `faiss_id` 双向对应。
- **删文档的顺序**：先按 `faiss_id` 从索引移向量，再让外键级联删数据库记录；反过来会留下悬空向量。
- **模型只在进程内加载一次**：`app/core/` 下全部做懒加载单例，8G 显存靠错峰加载。
- **索引可重建**：`data/uploads/` 保留原始文件，任何索引丢失都能从原始文件重建。

## 评测指标（目标值）

| 指标 | 目标 |
|---|---|
| 召回率 Recall@5 | ≥ 85% |
| 答案忠实度 | ≥ 90% |
| 引用正确率 | ≥ 95% |
| 拒答正确率 | ≥ 95% |

运行 `python eval/run_eval.py` 复现指标。

## 开发计划

- [x] 第 1 周：最小闭环（上传 → 分块 → 入库 → 问答）
- [ ] 第 2 周：混合检索 + 重排
- [ ] 第 3 周：分块策略对比实验
- [ ] 第 4 周：引用展示 + 拒答
- [ ] 第 5 周：评测集与指标
- [ ] 第 6 周：README、演示视频
