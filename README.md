# 内部聊天室（Redis + MySQL）

一个 50 人以内的内部聊天室网站，使用 **Redis 作为实时状态层、MySQL 作为权威持久层**。

- 架构：分层单体 + 旁路缓存（Cache-Aside）+ 写后异步落库（Write-Behind）+ 热冷分层存储
- 登录：用户名 + 密码注册登录，密码只存哈希
- 实时：最近消息、在线人数、在线成员、刷屏限流
- 持久：历史消息分页、账号、登录审计
- 容灾：Redis 清空后可脚本重建，MySQL 不可用时已登录用户仍可聊天

仓库地址：<https://github.com/luodu222/24HCIPBigData1-2024103051126-ZhangZhenyu>

## 一、系统架构

```mermaid
flowchart LR
    U[浏览器] --> V[Flask 视图层]
    V --> R[实时服务层]
    V --> P[持久服务层]
    R --> Redis[(Redis 热区)]
    P --> MySQL[(MySQL 冷区)]
    Redis -->|chat:pending| A[归档线程]
    A -->|INSERT IGNORE| MySQL
    MySQL -->|rebuild.py| Redis
```

| 层 / 组件 | 职责 | 约束 |
|---|---|---|
| 视图层 `app/views` | 页面渲染、表单校验、登录态传递 | 不直接连接 Redis / MySQL |
| 实时服务层 `realtime.py` | 令牌、热窗口、刷屏判定、在线集合、心跳 | 不落库，不做历史分页 |
| 持久服务层 `persistent.py` | 账号、归档、审计、历史分页 | 不参与毫秒级限流 |
| 认证服务 `auth.py` | 密码哈希与校验 | 不访问存储 |
| 归档机制 `archive.py` | 批量、幂等写入 MySQL | 不修改热窗口 |
| Redis 热区 | 当前会话、最近 200 条消息、在线状态、限流标记 | 不作唯一数据源 |
| MySQL 冷区 | 历史消息、账号、审计日志 | 不承担实时判定 |

## 二、技术栈

| 组件 | 版本 |
|---|---|
| Python | 3.12 |
| Flask | 2.3 |
| Redis | 7.2.5（Memurai 4.1.2，Windows 服务，端口 6379） |
| MySQL | 8.0.44（端口 3306，库 `chat`） |
| redis-py | 5.0 |
| pymysql | 1.1 |

## 三、快速开始

### 1. 准备环境

确保 MySQL 与 Redis（Memurai）服务已启动：

```bash
Get-Service MySQL80,Memurai
```

### 2. 建库建表

```bash
mysql -u root -p < sql/init_chat.sql
```

默认连接参数在 `app/config.py`，也可以通过环境变量覆盖：

```text
CHAT_MYSQL_HOST / CHAT_MYSQL_PORT / CHAT_MYSQL_USER / CHAT_MYSQL_PASSWORD / CHAT_MYSQL_DB
CHAT_REDIS_HOST / CHAT_REDIS_PORT / CHAT_REDIS_DB
```

### 3. 安装依赖并启动

```bash
pip install -r requirements.txt
python app.py
```

浏览器打开 <http://127.0.0.1:5000>，先注册用户名和密码，再登录。

启动时会自动拉起归档线程（daemon），无需单独运行。

## 四、目录结构

```text
app.py                 应用入口，启动 Flask 与归档线程
app/
  config.py            双库连接参数与业务常量
  archive.py           Write-Behind 归档线程
  models/
    mysql.py           MySQL 短连接封装（带超时）
    redis_client.py    Redis 客户端单例
    redis_keys.py      Redis key 统一命名
  services/
    auth.py            密码哈希与校验
    realtime.py        Redis 实时服务
    persistent.py      MySQL 持久服务
  views/routes.py      Flask 路由
  templates/           登录、注册、聊天页面
  static/style.css
scripts/rebuild.py     Redis 清空后的重建与对账
tests/                 并发、性能测试脚本
sql/init_chat.sql      建库建表脚本
docs/                  架构说明与测试证据
```

## 五、功能说明

### 1. 注册与登录

- 用户名 1～32 位，密码 6～64 位
- 用户名唯一性由 MySQL 唯一索引 `uk_nickname` 最终裁决
- 密码使用 Werkzeug 哈希后存入 `account.password_hash`，不保存明文
- 登录成功签发随机令牌，Redis `SETEX` 30 分钟，每次请求滑动续期
- 令牌存放在浏览器 `sessionStorage`，**同一浏览器的多个标签页可以分别登录不同账号**
- 接口通过 `X-Token` 请求头携带令牌，服务端兼容旧 Cookie

### 2. 发送消息与限流

- 单条消息最多 500 字
- 同一用户 120 秒内不能重复发送相同内容，用 `SET NX EX 120` 原子占位
- 消息写入 `chat:hot`（最近 200 条）和 `chat:pending`（待归档队列）后立即返回
- 不在发送请求中等待 MySQL 落库

### 3. 最近消息与历史消息

- 最近消息：`LRANGE chat:hot 0 19`，首屏 20 条
- 热窗口为空时回源 MySQL 最近 200 条并回填，不会把全量历史灌回内存
- 历史消息：MySQL 按 `seq < cursor` 游标分页，每页 20 条，向前翻更早消息

### 4. 在线用户

- 登录/发消息时更新 `chat:online` 与 `chat:active`
- 页面每 3 秒刷新在线人数与昵称列表
- 超过 10 分钟无活动由 `sweep_offline` 清理
- 登出只注销当前标签页的令牌，不影响其他已登录标签页

### 5. 消息归档

- 发送消息时同步写入 `chat:pending`
- 归档线程每 0.5 秒批量 `LPOP`，批量写入 `message` 表
- `idempotent_key` 在 Redis 消息体与 MySQL 唯一索引 `uk_idem` 中共用同一值
- 重复归档由 `INSERT IGNORE` 丢弃，保证幂等

## 六、数据架构

### 1. MySQL（`chat` 库）

| 表 | 作用 | 关键字段 / 约束 |
|---|---|---|
| `account` | 账号表 | `nickname`（唯一）、`password_hash`、`created_at`、`last_login`、`status` |
| `message` | 消息历史表 | `idempotent_key`（唯一）、`nickname`、`content`、`sent_at`、`seq`；索引 `idx_sent`、`idx_nick_seq` |
| `audit` | 登录/登出审计 | `nickname`、`action`、`ip`、`ts`；索引 `idx_nick_ts` |

两库通过用户名做逻辑关联，不建外键、不做跨库 JOIN；`message` 表冗余存发送者用户名，读历史不需要关联 `account`。

### 2. Redis（前缀 `chat:`）

| key | 类型 | 用途 | 过期 / 控长 | 能否重建 |
|---|---|---|---|---|
| `chat:names` | Set | 用户名集合 | 不过期 | 能从 `account` 全量重建 |
| `chat:token:<token>` | String | 登录令牌 | 1800 秒 | 不能，需重新登录 |
| `chat:hot` | List | 最近消息窗口 | `LTRIM 0 199` | 能从 `message` 最近 200 条重建 |
| `chat:online` | Set | 在线成员 | 定时清理 | 不能（易失） |
| `chat:active` | Hash | 用户名到最近活跃时间 | 定时清理 | 不能（易失） |
| `chat:spam:<user>:<hash>` | String | 重复内容标记 | 120 秒 | 不需要 |
| `chat:pending` | List | 待归档消息队列 | 归档线程消费 | 不重建 |
| `chat:seq` | String | 全局消息序号 | 不过期 | 可从历史推算 |

## 七、一致性与恢复

- **读**：Cache-Aside，先读 Redis 热窗口；未命中回源 MySQL，只回填最近 200 条。
- **写**：Write-Behind，请求只写 Redis 即返回；归档线程异步批量落 MySQL。
- **幂等**：消息幂等键在 Redis 与 MySQL 共用，重复归档被唯一索引丢弃。
- **唯一性**：用户名由 MySQL `uk_nickname` 最终裁决，Redis 集合只作缓存。
- **可恢复**：`python scripts/rebuild.py --wipe` 模拟清空 Redis 后从 MySQL 重建用户名集合与最近 200 条消息，并输出对账差异。
- **丢失窗口**：进程在归档周期内被杀死，会丢失 `chat:pending` 中尚未落库的消息，窗口约为 0.5～1 秒。

### 故障分支

| 故障 | 现象与处理 |
|---|---|
| MySQL 不可用 | 新用户无法注册/登录（密码校验依赖 MySQL）；已登录用户仍可凭 Redis 令牌聊天，恢复后归档补写 |
| Redis 被清空 | 用 `scripts/rebuild.py` 从 MySQL 重建用户名集合与最近 200 条，历史消息不受影响 |
| 归档中断 | 归档线程捕获异常后继续重试；重启后继续消费 `chat:pending` |

## 八、验收对照

### 功能需求

| 编号 | 需求 | 实现 | 状态 |
|---|---|---|---|
| F1 | 用户名 + 密码注册/登录，用户名唯一 | 唯一索引 + 密码哈希 | 通过 |
| F2 | 30 分钟无操作需重新登录 | 令牌 TTL + 滑动续期 | 通过 |
| F3 | 进入聊天室显示最近 20 条 | `LRANGE chat:hot 0 19` | 通过 |
| F4 | 单条 ≤500 字，120 秒重复内容拒绝并提示剩余秒数 | 长度校验 + `SET NX EX 120` | 通过 |
| F5 | 在线人数与昵称列表，10 分钟无活动离线 | `chat:online` + `chat:active` + 清理 | 通过 |
| F6 | 历史每页 20 条向前翻，到最早页有提示 | MySQL 游标分页 + `has_more` | 通过 |
| F7 | 热窗口不超过 200 条，更早消息走 MySQL | `LTRIM 0 199` | 通过 |

### 非功能需求

| 编号 | 需求 | 最近实测 |
|---|---|---|
| N1 | 并发下用户名唯一、限流准确 | 10 线程 × 10 轮：注册成功 1 次；刷屏放行 1 次、拒绝 99 次 |
| N2 | 发送接口 P95 < 100ms 且不随历史增长 | 历史少时 P95 0.28ms；历史 1000 条时 P95 0.27ms |
| N3 | 消息发送到出现在 MySQL ≤ 3 秒 | 0.133s |
| N4 | 清空 Redis 后可重建，对账差异为 0 | 用户名差异 0、消息差异 0 |

测试脚本：

```bash
python tests/test_concurrent.py   # N1 并发验证
python tests/test_perf.py         # N2 / N3 性能与落地时延
python scripts/rebuild.py --wipe  # N4 清空重建与对账
```

测试结果文件：`docs/并发测试结果.txt`、`docs/性能测试结果.txt`、`docs/重建对账结果.txt`。
架构说明：`docs/架构与数据架构说明.md`。

## 九、Trae 使用说明

本项目在 Trae 中完成：

- **环境**：在 Trae 打开项目根目录，用内置终端安装依赖、启动服务、执行测试
- **编码**：源码在 Trae 编辑器中编写；使用 AI 对话辅助分析报错、生成初稿并人工修订
- **调试**：在 Trae 内置终端运行 `python app.py`、测试脚本和 SQL 查询，根据报错定位修复
- **版本管理**：使用 Trae 源代码管理面板暂存、提交和推送，提交信息采用 `feat:`、`fix:`、`test:`、`docs:`、`refactor:` 前缀
- **过程证据**：编辑与终端截图、源代码管理截图、GitHub 仓库截图、AI 对话记录用于实训报告

## 十、常见问题

**1. Navicat 里看不到 Redis 数据？**

Navicat 连接的是 MySQL。Redis 需要用 Memurai 命令行查看：

```bash
& 'C:\Program Files\Memurai\memurai-cli.exe' keys "chat:*"
& 'C:\Program Files\Memurai\memurai-cli.exe' llen chat:hot
& 'C:\Program Files\Memurai\memurai-cli.exe' smembers chat:online
```

**2. 发完消息在 MySQL 里查不到？**

归档是异步的，默认每 0.5 秒扫描一次，等 1～2 秒再刷新即可；`/api/health` 的 `pending` 可看待归档条数。

**3. 两个窗口登录不同账号会互相覆盖吗？**

不会。令牌存放在每个标签页独立的 `sessionStorage`，接口通过 `X-Token` 头携带，两个窗口可以分别登录 zzy 和 wh。

**4. MySQL 停了还能聊天吗？**

已登录用户仍可发送和查看热消息；新用户无法登录，因为密码校验必须查询 MySQL。

**5. 热窗口为什么只有 200 条？**

内存数据量必须可控。更早的消息全量保存在 MySQL，通过历史消息分页查询。
