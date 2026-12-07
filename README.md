# 聊天室网站（项目一）

用 Redis（实时状态层）+ MySQL（权威持久层）开发的内部聊天室网站。
分层单体架构 + 旁路缓存（Cache-Aside）+ 写后异步落库（Write-Behind）+ 热冷分层存储。

## 技术栈
- Python 3.12 / Flask 2.3
- Redis 7.2.5（Memurai 4.1.2，Windows 服务，端口 6379）
- MySQL 8.0.44（端口 3306，库 `chat`）
- redis-py 5.0 / pymysql 1.1

## 快速开始

```bash
# 1. 建库建表（首次，root 密码 123456）
mysql -u root -p < sql/init_chat.sql

# 2. 安装依赖
pip install -r requirements.txt

# 3. 启动（自动拉起归档线程）
python app.py
```

浏览器打开 <http://127.0.0.1:5000>，先注册用户名和密码，再登录进入。

## 目录结构

```
app.py                 应用入口
app/
  config.py            双库连接与业务常量
  archive.py           归档线程（Write-Behind）
  models/
    mysql.py           MySQL 连接封装
    redis_client.py    Redis 客户端单例
    redis_keys.py      Redis key 统一命名
  services/
    auth.py           密码哈希与校验（不直接访问存储）
    realtime.py        Redis 实时服务（去重/令牌/热窗口/限流/在线）
    persistent.py      MySQL 持久服务（账号/归档/审计/历史）
  views/
    routes.py          Flask 路由（视图层不直接调存储客户端）
  templates/           登录、注册、聊天页面
  static/style.css
scripts/rebuild.py     Redis 清空后的重建 + 对账脚本
tests/                 并发、性能测试脚本
sql/init_chat.sql      建库建表
docs/                  架构说明 + 测试证据
```

## 功能与验收对照

| 编号 | 功能 | 实现要点 |
|---|---|---|
| F1 | 用户名 + 密码注册/登录，用户名唯一 | 注册 `uk_nickname` 唯一索引 + 密码哈希存储 |
| F2 | 30 分钟无操作重登 | 令牌 `SETEX 1800` + 滑动续期；令牌存 sessionStorage，多标签页可分别登录不同账号 |
| F3 | 进入显示最近 20 条 | `LRANGE chat:hot 0 19`，空则回源 |
| F4 | 发送 ≤500 字、120 秒重复内容拒绝 | `SET NX EX 120` 刷屏占位 |
| F5 | 在线人数/昵称、10 分钟超时 | `chat:online` Set + `chat:active` Hash 心跳 |
| F6 | 历史每页 20 条向前翻 | MySQL `seq < cursor` 游标分页 |
| F7 | 热窗口 ≤200 条 | `LPUSH` + `LTRIM 0 199` |

## 一致性策略
- **读**：旁路缓存，先读 Redis 热窗口，未命中回源 MySQL 且只回填最近 200 条。
- **写**：写后异步落库，发送只写 Redis 即返回，归档线程批量 `INSERT IGNORE` 落 MySQL，幂等键唯一索引去重。
- **恢复**：`python scripts/rebuild.py --wipe` 模拟清空 + 重建，对账差异为 0。

## 测试证据
见 `docs/并发测试结果.txt`、`docs/性能测试结果.txt`。

## 开关与降级
- MySQL 不可用：新用户无法注册/登录（密码校验依赖 MySQL），已登录会话仍可聊天，恢复后归档补写。
- Redis 被清空：运行重建脚本从 MySQL 恢复用户名集合与最近 200 条消息。
