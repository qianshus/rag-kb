-- =============================================================
-- RAG 知识库系统 · MySQL 建表脚本
-- 适用版本：MySQL 8.0.12 及以上（已按 8.0.12 特性下限编写并验证）
-- 字符集：utf8mb4 / utf8mb4_0900_ai_ci
-- 说明：共 6 张表 —— users / knowledge_bases / documents / chunks /
--       conversations / messages
--       向量数据不落 MySQL，chunks.faiss_id 指向 FAISS 索引中的位置
--
-- 【8.0.12 兼容性说明】本脚本刻意未使用以下高版本特性，后续维护请勿添加：
--   1. CHECK 约束            —— 8.0.16 起才真正校验；8.0.12 会接受语法但
--                               静默丢弃，既不建约束也不报错，加了等于没加；
--   2. 函数索引 ((expr))     —— 8.0.13 起才支持，8.0.12 执行报 1064 语法错误；
--   3. 列默认值表达式        —— DEFAULT (expr) 同样 8.0.13 起才支持。
--   本脚本实际用到的特性下限均低于 8.0.12，可放心执行：
--     utf8mb4_0900_ai_ci 排序规则（8.0.0+）、JSON 类型（5.7+）、
--     ngram 中文全文索引（5.7.6+）、DATETIME 自动时间戳（5.6.5+）。
-- =============================================================

-- 显式声明客户端字符集：命令行导入时若客户端默认非 utf8mb4，
-- 中文注释与 '新对话' 默认值会乱码，这一句必须放在建库之前
SET NAMES utf8mb4;

-- ---------- 0. 建库 ----------
CREATE DATABASE IF NOT EXISTS `rag_kb`
    DEFAULT CHARACTER SET utf8mb4
    DEFAULT COLLATE utf8mb4_0900_ai_ci;

USE `rag_kb`;

-- 如需重建，取消下面注释（注意会清空数据，且受外键顺序约束）
-- SET FOREIGN_KEY_CHECKS = 0;
-- DROP TABLE IF EXISTS `messages`;
-- DROP TABLE IF EXISTS `conversations`;
-- DROP TABLE IF EXISTS `chunks`;
-- DROP TABLE IF EXISTS `documents`;
-- DROP TABLE IF EXISTS `knowledge_bases`;
-- DROP TABLE IF EXISTS `users`;
-- SET FOREIGN_KEY_CHECKS = 1;


-- ---------- 1. 用户表 ----------
CREATE TABLE IF NOT EXISTS `users` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '用户ID',
    `username`      VARCHAR(50)     NOT NULL                COMMENT '登录用户名',
    `password_hash` VARCHAR(255)    NOT NULL                COMMENT '密码哈希（bcrypt/argon2）',
    `nickname`      VARCHAR(50)     NOT NULL DEFAULT ''     COMMENT '昵称',
    `email`         VARCHAR(120)             DEFAULT NULL   COMMENT '邮箱，可空',
    `status`        TINYINT         NOT NULL DEFAULT 1      COMMENT '状态：1正常 0停用',
    `last_login_at` DATETIME                 DEFAULT NULL   COMMENT '最近登录时间',
    `created_at`    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `updated_at`    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_username` (`username`),
    UNIQUE KEY `uk_email` (`email`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_0900_ai_ci
  COMMENT = '用户表';


-- ---------- 2. 知识库表 ----------
-- 分块参数放在库级别，便于按库做对比实验
CREATE TABLE IF NOT EXISTS `knowledge_bases` (
    `id`              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '知识库ID',
    `user_id`         BIGINT UNSIGNED NOT NULL                COMMENT '所属用户ID',
    `name`            VARCHAR(100)    NOT NULL                COMMENT '知识库名称',
    `description`     VARCHAR(500)    NOT NULL DEFAULT ''     COMMENT '描述',
    `embedding_model` VARCHAR(80)     NOT NULL DEFAULT 'bge-m3' COMMENT '嵌入模型名',
    `embedding_dim`   SMALLINT        NOT NULL DEFAULT 1024   COMMENT '向量维度，本期固定1024',
    `chunk_size`      SMALLINT        NOT NULL DEFAULT 512    COMMENT '分块长度（token）',
    `chunk_overlap`   SMALLINT        NOT NULL DEFAULT 64     COMMENT '分块重叠（token）',
    `top_k`           SMALLINT        NOT NULL DEFAULT 5      COMMENT '召回条数',
    `score_threshold` DECIMAL(4,3)    NOT NULL DEFAULT 0.500  COMMENT '相似度阈值，低于则拒答',
    `doc_count`       INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '文档数（冗余计数）',
    `chunk_count`     INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '分块数（冗余计数）',
    `status`          TINYINT         NOT NULL DEFAULT 1      COMMENT '状态：1正常 0停用',
    `created_at`      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `updated_at`      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_user_updated` (`user_id`, `updated_at`),
    CONSTRAINT `fk_kb_user` FOREIGN KEY (`user_id`)
        REFERENCES `users` (`id`) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_0900_ai_ci
  COMMENT = '知识库表';


-- ---------- 3. 文档表 ----------
CREATE TABLE IF NOT EXISTS `documents` (
    `id`          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '文档ID',
    `kb_id`       BIGINT UNSIGNED NOT NULL                COMMENT '所属知识库ID',
    `filename`    VARCHAR(255)    NOT NULL                COMMENT '原始文件名',
    `file_type`   VARCHAR(20)     NOT NULL DEFAULT ''     COMMENT '文件类型：pdf/docx/md/txt/xlsx',
    `file_size`   BIGINT UNSIGNED NOT NULL DEFAULT 0      COMMENT '文件大小（字节）',
    `file_path`   VARCHAR(500)    NOT NULL DEFAULT ''     COMMENT '对象存储/本地路径',
    `file_hash`   CHAR(64)        NOT NULL DEFAULT ''     COMMENT '文件SHA-256，用于秒传与去重',
    `status`      VARCHAR(20)     NOT NULL DEFAULT 'pending'
                  COMMENT '处理状态：pending待处理 parsing解析中 indexed已完成 failed失败',
    `error_msg`   VARCHAR(500)    NOT NULL DEFAULT ''     COMMENT '失败原因',
    `chunk_count` INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '切分出的块数',
    `created_at`  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `updated_at`  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_kb_hash` (`kb_id`, `file_hash`),
    KEY `idx_kb_status` (`kb_id`, `status`),
    CONSTRAINT `fk_doc_kb` FOREIGN KEY (`kb_id`)
        REFERENCES `knowledge_bases` (`id`) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_0900_ai_ci
  COMMENT = '文档表';


-- ---------- 4. 分块表 ----------
-- faiss_id 是核心：MySQL 只存原文与元数据，向量本体在 FAISS 里
-- faiss_id 与向量索引中 IndexIDMap 的自定义 ID 一一对应
CREATE TABLE IF NOT EXISTS `chunks` (
    `id`           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '分块ID',
    `doc_id`       BIGINT UNSIGNED NOT NULL                COMMENT '所属文档ID',
    `kb_id`        BIGINT UNSIGNED NOT NULL                COMMENT '所属知识库ID（冗余，便于按库过滤）',
    `chunk_index`  INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '在文档内的序号，从0开始',
    `content`      TEXT            NOT NULL                COMMENT '分块正文',
    `token_count`  SMALLINT        NOT NULL DEFAULT 0      COMMENT 'token 数',
    `section_path` VARCHAR(500)    NOT NULL DEFAULT ''     COMMENT '章节路径，如 1.2 安装步骤',
    `page_no`      INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '页码，用于引用定位，无则0',
    `faiss_id`     BIGINT UNSIGNED NOT NULL                COMMENT 'FAISS 向量索引中的位置ID',
    `embedded`     TINYINT         NOT NULL DEFAULT 0      COMMENT '是否已向量化：1是 0否',
    `created_at`   DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_faiss_id` (`faiss_id`),
    KEY `idx_doc_chunk` (`doc_id`, `chunk_index`),
    KEY `idx_kb_embedded` (`kb_id`, `embedded`),
    -- 中文全文检索：ngram 分词器，替代 Elasticsearch 的 BM25 通道
    FULLTEXT KEY `ft_content` (`content`) WITH PARSER ngram,
    CONSTRAINT `fk_chunk_doc` FOREIGN KEY (`doc_id`)
        REFERENCES `documents` (`id`) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_0900_ai_ci
  COMMENT = '文档分块表（原文与元数据，向量在FAISS）';


-- ---------- 5. 会话表 ----------
CREATE TABLE IF NOT EXISTS `conversations` (
    `id`         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '会话ID',
    `user_id`    BIGINT UNSIGNED NOT NULL                COMMENT '所属用户ID',
    `kb_id`      BIGINT UNSIGNED NOT NULL                COMMENT '绑定的知识库ID（一会话一库）',
    `title`      VARCHAR(100)    NOT NULL DEFAULT '新对话' COMMENT '会话标题',
    `msg_count`  INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '消息数（冗余计数）',
    `deleted`    TINYINT         NOT NULL DEFAULT 0      COMMENT '软删除：1已删除 0正常',
    `created_at` DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `updated_at` DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_user_deleted_updated` (`user_id`, `deleted`, `updated_at`),
    CONSTRAINT `fk_conv_user` FOREIGN KEY (`user_id`)
        REFERENCES `users` (`id`) ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT `fk_conv_kb` FOREIGN KEY (`kb_id`)
        REFERENCES `knowledge_bases` (`id`) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_0900_ai_ci
  COMMENT = '会话表';


-- ---------- 6. 消息表 ----------
-- role 用 ENUM 约束，值必须小写，与前端判断 msg.role === 'user' 一致
-- sources 存引用来源 JSON，便于前端渲染引用卡片
CREATE TABLE IF NOT EXISTS `messages` (
    `id`              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '消息ID',
    `conversation_id` BIGINT UNSIGNED NOT NULL                COMMENT '所属会话ID',
    `role`            ENUM('system','user','assistant') NOT NULL COMMENT '角色：system/user/assistant',
    `content`         MEDIUMTEXT      NOT NULL                COMMENT '消息正文，支持Markdown',
    `sources`         JSON                     DEFAULT NULL   COMMENT '引用来源：[{doc_id,chunk_id,page_no,score}]',
    `token_usage`     INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '消耗token数',
    `latency_ms`      INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '生成耗时（毫秒）',
    `created_at`      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    -- 联合索引：取某会话最近N条消息的核心查询走这里
    KEY `idx_conv_created` (`conversation_id`, `created_at`),
    CONSTRAINT `fk_msg_conv` FOREIGN KEY (`conversation_id`)
        REFERENCES `conversations` (`id`) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_0900_ai_ci
  COMMENT = '消息表';


-- =============================================================
-- 执行完建表脚本后，用下面的步骤分步自检。
--
-- ⚠️ 重要提示：在 Navicat/Workbench 等图形客户端里，SELECT 语句必须
--    完整选中「SELECT ... FROM ... WHERE ... LIMIT」整行再执行；
--    如果只从 MATCH 开始选中，会直接报 1064 语法错误。
--
-- 推荐做法：直接执行同目录下的 mysql_verify.sql，它会按顺序完成
-- 6 步自检并插入一条测试数据验证全文索引。
-- =============================================================
-- 第1步：查看全部表（应看到6张表）：
-- SHOW TABLES;
--
-- 第2步：确认全文索引存在（Key_name 应显示 ft_content）：
-- SHOW INDEX FROM chunks WHERE Key_name = 'ft_content';
--
-- 第3步：插入测试数据（全文索引必须有数据才能验证）：
-- INSERT IGNORE INTO users (id, username, password_hash) VALUES (1,'test','$2b$12$x');
-- INSERT IGNORE INTO knowledge_bases (id,user_id,name) VALUES (1,1,'测试库');
-- INSERT IGNORE INTO documents (id,kb_id,filename,file_hash,status)
--   VALUES (1,1,'install.pdf',SHA2('install.pdf',256),'indexed');
-- INSERT IGNORE INTO chunks (id,doc_id,kb_id,chunk_index,content,faiss_id)
--   VALUES (1,1,1,0,'软件安装步骤：下载安装包，双击运行完成安装。',1);
--
-- 第4步：验证中文全文检索（必须整行选中再执行）：
-- SELECT id, doc_id, chunk_index FROM chunks
--   WHERE MATCH(content) AGAINST('安装' IN BOOLEAN MODE) LIMIT 5;


-- ---------- 7. 演示账号（已移除自动插入）----------
-- 旧版 init_db.sql 里硬编码了 admin/admin123 弱口令，存在安全隐患。
-- 自 v0.2.0 起：首次启动时系统会自动生成 admin 账号与 12 位随机强密码，
-- 写入项目根目录 .env.admin_credentials 文件（仅生成一次）。
-- 如果你要自己预置账号，手动执行以下语句（密码请用 bcrypt 哈希后填入）：
-- INSERT INTO `users` (`username`, `password_hash`, `nickname`, `status`)
--   VALUES ('your_name', '$2b$12$...your_bcrypt_hash...', '管理员', 1);
