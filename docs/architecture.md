# 架构与技术选型

## 技术栈
| 层 | 选型 | 理由 |
|---|---|---|
| 后端框架 | FastAPI + uvicorn | 异步；Pydantic 请求校验；自带 OpenAPI 文档（/docs） |
| ORM | SQLAlchemy 2.x | `Session` + `select()` 风格；保留少量手写 SQL 用于执行计划分析 |
| 数据库 | MySQL 8.0（utf8mb4） | 账号、卡牌、抽卡日志、赛季状态持久化 |
| 缓存/排行 | Redis 7 + redis-py | String+TTL 查询缓存；ZSET 排行榜；INCR 保底计数 |
| 前端 | 静态 HTML + 原生 JS（fetch） | 由 FastAPI StaticFiles 伺服 |
| 测试 | pytest + httpx | 抽卡概率分布、保底触发 |
| 配置 | python-dotenv + `.env` | 连接串不入库 |

## MVP 范围
- 卡池：N 种卡牌按权重随机；单抽/十连；硬保底计数（阈值触发最高稀有度）
- 编队：从已有卡牌选 ≤6 张
- 模拟作战：服务端自动结算（战力聚合 + 随机扰动），产出胜负与积分
- 赛季与排行榜：积分写入 Redis ZSET，Top 50；赛季支持手动重置

明确不做：WebSocket 长连接、帧同步、真实战斗逻辑、bcrypt（用 hashlib 加盐替代）、容器化部署。

## 数据模型
六张表：`users / cards / user_cards / gacha_logs / seasons / battle_results`
- 联合索引：`gacha_logs(user_id, created_at)`
- 外键：`user_cards → users, cards`
- DDL / 字段定义：待补

## API 清单
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | /register | 注册，用户名唯一约束（IntegrityError → 409） |
| POST | /gacha | 抽卡，body: count=1\|10，单事务 |
| GET | /cards/me | 我的卡牌 |
| POST | /battle | 模拟作战结算 |
| GET | /leaderboard | ZREVRANGE Top50 + ZREVRANK 我的排名 |
| GET | /cards | 公共卡牌列表（Redis 缓存） |

## 缓存设计
- 缓存对象 / key 命名 / TTL / 失效策略：待补
- 一致性策略：先更 DB 再删缓存（cache-aside）

## 关键设计点
1. 抽卡单事务：扣资源、写 user_cards、写 gacha_logs、更新保底计数四步同生共死；中途异常整体回滚
2. 排行榜用 Redis ZSET 而非 MySQL `ORDER BY`：ZSET 插入 O(logN)，MySQL 实时全表排序不可扩展
3. 保底计数 Redis INCR 原子递增；Redis 故障时的保底数据来源与恢复策略：待补

## 启动步骤
待补
