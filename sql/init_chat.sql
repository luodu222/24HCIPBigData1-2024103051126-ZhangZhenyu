-- ============================================================
-- 项目一：聊天室网站 - MySQL 建库建表脚本
-- 执行方式：mysql -u root -p < sql/init_chat.sql
-- 或在 MySQL Workbench / 命令行中 Source 本文件
-- ============================================================

CREATE DATABASE IF NOT EXISTS chat DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE chat;

-- 账号表：唯一性的最终裁决
CREATE TABLE IF NOT EXISTS account (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  nickname VARCHAR(32) NOT NULL COMMENT '用户名（唯一）',
  password_hash VARCHAR(255) NOT NULL COMMENT '密码哈希（不存明文）',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  last_login DATETIME NULL COMMENT '最近登录时间',
  status TINYINT NOT NULL DEFAULT 1 COMMENT '状态：1正常 0禁用',
  UNIQUE KEY uk_nickname (nickname)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='账号表';

-- 消息表：历史消息，幂等键保证归档不重复
CREATE TABLE IF NOT EXISTS message (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  idempotent_key VARCHAR(64) NOT NULL COMMENT '幂等键（Redis 消息体共用）',
  nickname VARCHAR(32) NOT NULL COMMENT '发送者昵称（冗余，避免 JOIN）',
  content VARCHAR(500) NOT NULL COMMENT '消息内容',
  sent_at DATETIME(3) NOT NULL COMMENT '发送时间',
  seq BIGINT NOT NULL COMMENT '序号（Redis 分配，用于昵称+序号复合索引）',
  UNIQUE KEY uk_idem (idempotent_key),
  KEY idx_sent (sent_at),
  KEY idx_nick_seq (nickname, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='消息历史表';

-- 审计表：登录/登出流水
CREATE TABLE IF NOT EXISTS audit (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  nickname VARCHAR(32) NOT NULL COMMENT '昵称',
  action VARCHAR(10) NOT NULL COMMENT '动作：login / logout',
  ip VARCHAR(64) NULL COMMENT '来源 IP',
  ts DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '时间',
  KEY idx_nick_ts (nickname, ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='登录审计表';

-- 验证
SHOW TABLES;
