-- =============================================================
-- RAG 知识库系统 · 建表后自检脚本（配合 init_db.sql 使用）
-- 用法：mysql -u root -p --default-character-set=utf8mb4 < scripts/mysql_verify.sql
--
-- 说明：6 步顺序自检，只读查询 + 可重复执行的 INSERT IGNORE，
--       不会破坏已有数据。最后一步插入一条测试数据，
--       用来验证 ngram 中文全文索引是真的能检索，而不是只建了个空壳。
--
-- ⚠️ 在 Navicat / Workbench 里手工执行时，MATCH ... AGAINST 这类语句
--    必须整行选中（从 SELECT 到 LIMIT）再执行，只选一半会报 1064。
--    用命令行导入则无此问题。
-- =============================================================
SET NAMES utf8mb4;
USE `rag_kb`;

-- 第1步：应看到 6 张表
SELECT '第1步：表清单（应 6 张）' AS step, '' AS note;
SHOW TABLES;

-- 第2步：确认中文全文索引存在，Key_name 应显示 ft_content、Index_type 应为 FULLTEXT
--        返回空 = 这张表是用 SQLAlchemy 的 create_all() 建的，必须重建
SELECT '第2步：ngram 全文索引（应有 ft_content / FULLTEXT）' AS step, '' AS note;
SHOW INDEX FROM chunks WHERE Key_name = 'ft_content';

-- 第3步：确认 6 个外键都在
--        应有 fk_kb_user / fk_doc_kb / fk_chunk_doc / fk_conv_user / fk_conv_kb / fk_msg_conv
SELECT '第3步：外键清单（应 6 个）' AS step, '' AS note;
SELECT TABLE_NAME, CONSTRAINT_NAME, REFERENCED_TABLE_NAME
FROM information_schema.KEY_COLUMN_USAGE
WHERE TABLE_SCHEMA = DATABASE()
  AND REFERENCED_TABLE_NAME IS NOT NULL
ORDER BY TABLE_NAME, CONSTRAINT_NAME;

-- 第4步：确认主键/外键列是无符号 BIGINT（COLUMN_TYPE 应含 unsigned）
--        有符号与无符号混用时外键建不起来（errno 3780）
SELECT '第4步：id 列类型（COLUMN_TYPE 应含 unsigned）' AS step, '' AS note;
SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE()
  AND COLUMN_NAME IN ('id', 'user_id', 'kb_id', 'doc_id', 'conversation_id')
ORDER BY TABLE_NAME, COLUMN_NAME;

-- 第5步：插入测试数据（可重复执行，不会重复插入）
SELECT '第5步：插入测试数据' AS step, '' AS note;
INSERT IGNORE INTO users (id, username, password_hash) VALUES (1, 'test', '$2b$12$x');
INSERT IGNORE INTO knowledge_bases (id, user_id, name) VALUES (1, 1, '测试库');
INSERT IGNORE INTO documents (id, kb_id, filename, file_hash, status)
  VALUES (1, 1, 'install.pdf', SHA2('install.pdf', 256), 'indexed');
INSERT IGNORE INTO chunks (id, doc_id, kb_id, chunk_index, content, faiss_id)
  VALUES (1, 1, 1, 0, '软件安装步骤：下载安装包，双击运行完成安装。', 1);

-- 第6步：验证中文全文检索，两种模式各跑一次（两个查询都应有 1 条结果）
SELECT '第6步a：BOOLEAN MODE 短词检索' AS step, '' AS note;
SELECT id, doc_id, chunk_index FROM chunks
  WHERE MATCH(content) AGAINST('安装' IN BOOLEAN MODE) LIMIT 5;

SELECT '第6步b：NATURAL LANGUAGE MODE 整句检索' AS step, '' AS note;
SELECT id, doc_id, chunk_index FROM chunks
  WHERE MATCH(content) AGAINST('软件安装步骤' IN NATURAL LANGUAGE MODE) LIMIT 5;

-- 自检完成后如需清理测试数据，执行下面这段（会级联清掉 chunks/documents/knowledge_bases）
-- DELETE FROM users WHERE id = 1;
