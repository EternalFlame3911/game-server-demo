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
- 模拟作战：PvP 服务端自动结算（双方战力聚合 + 随机扰动），产出胜负与积分
- 赛季与排行榜：积分写入 Redis ZSET，Top 50；赛季支持手动重置

明确不做：WebSocket 长连接、帧同步、真实战斗逻辑、bcrypt（用 hashlib 加盐替代）、容器化部署。

## 数据模型
全局：`ENGINE=InnoDB DEFAULT CHARSET=utf8mb4`。

```sql
CREATE TABLE users (
    user_id    BIGINT       NOT NULL AUTO_INCREMENT,
    username   VARCHAR(64)  NOT NULL,
    password   VARCHAR(128) NOT NULL,                -- 加盐哈希非明文；sha256 hex 64 字符 + 盐
    resource   INT          NOT NULL DEFAULT 1000,  -- 抽卡货币，1 资源 = 1 抽
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id),
    UNIQUE KEY uk_username (username)               -- 业务不允许重名；并发重复由 DB 约束挡住
);

CREATE TABLE cards (
    card_id   BIGINT      NOT NULL AUTO_INCREMENT,
    card_name VARCHAR(64) NOT NULL,
    rarity    TINYINT     NOT NULL,                 -- 1..3 档；类别用整数，索引更小
    power     INT         NOT NULL,                 -- 战力，作战结算输入
    weight    INT         NOT NULL,                 -- 抽卡权重，gacha 按权重随机
    PRIMARY KEY (card_id),
    UNIQUE KEY uk_card_name (card_name)
);

CREATE TABLE user_cards (
    id          BIGINT   NOT NULL AUTO_INCREMENT,
    user_id     BIGINT   NOT NULL,
    card_id     BIGINT   NOT NULL,
    acquired_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),                               -- 方案 B：每次获得插一行，自增主键
    KEY idx_user_card (user_id, card_id),           -- 服务 GET /cards/me：user_id 过滤 + card_id 分组免临时表，COUNT(id) 走覆盖索引
    FOREIGN KEY (user_id) REFERENCES users(user_id),
    FOREIGN KEY (card_id) REFERENCES cards(card_id)
);

CREATE TABLE gacha_logs (
    gacha_id   BIGINT   NOT NULL AUTO_INCREMENT,
    user_id    BIGINT   NOT NULL,
    card_id    BIGINT   NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (gacha_id),
    KEY idx_user_time (user_id, created_at),        -- 服务"某用户抽卡历史按时间倒序"；EXPLAIN 演示素材
    FOREIGN KEY (user_id) REFERENCES users(user_id),
    FOREIGN KEY (card_id) REFERENCES cards(card_id)
);

CREATE TABLE seasons (
    season_id   BIGINT      NOT NULL AUTO_INCREMENT,
    season_name VARCHAR(64) NOT NULL,
    status      VARCHAR(8)  NOT NULL DEFAULT 'active',  -- active/closed；重置 = 旧赛季 closed + 新建 active
    PRIMARY KEY (season_id),
    UNIQUE KEY uk_season_name (season_name)
);

CREATE TABLE battle_results (
    battle_id   BIGINT   NOT NULL AUTO_INCREMENT,
    season_id   BIGINT   NOT NULL,
    user_a_id   BIGINT   NOT NULL,
    user_b_id   BIGINT   NOT NULL,
    deck_a      JSON     NOT NULL,                  -- 阵容快照（≤6 卡 id 数组），只读不查
    deck_b      JSON     NOT NULL,
    winner_id   BIGINT   NULL,                      -- 平局为 NULL
    score_delta INT      NOT NULL DEFAULT 0,        -- 胜者积分增量，排行榜数据源
    created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (battle_id),
    FOREIGN KEY (season_id)  REFERENCES seasons(season_id),
    FOREIGN KEY (user_a_id)  REFERENCES users(user_id),
    FOREIGN KEY (user_b_id)  REFERENCES users(user_id),
    FOREIGN KEY (winner_id)  REFERENCES users(user_id)
);
```

设计拍板：
- 抽卡货币：1 资源 = 1 抽，注册默认 1000
- user_cards 采用方案 B（每次获得一行），保留获得记录
- 作战为 PvP：user_a/user_b 双列；阵容快照用 JSON（只读不查，MVP 从简）
- 十连抽写 10 行 gacha_logs（每卡一行），日志粒度细、便于复盘保底
- 默认值一律放 DB 侧（`server_default`），手写 SQL 插入同样生效；ORM 侧 `default` 只在经 ORM 插入时生效
- 唯一约束显式命名（`uk_username` / `uk_card_name` / `uk_season_name`），便于 EXPLAIN 输出与索引名对应
- MySQL 会为每个外键自动创建索引（如 `gacha_logs` 实际多出 `KEY card_id`），上述 DDL 未显式写出

## 接口契约
统一错误格式：`{"detail": "<message>"}`（FastAPI HTTPException 默认）。状态码语义：422=Pydantic 校验失败，400=业务参数非法，404=资源不存在，409=唯一约束冲突。

### POST /register
- 入参(body)：username str 1..64；password str 8..64
- 201：`{"user_id": int, "username": str}`
- 409：username 已存在（UNIQUE 抛 IntegrityError 转换）
- 副作用：INSERT users（resource=1000；password=salt$sha256(salt+password)）；Redis HSET user:names user_id→username
- 事务：单 INSERT，隐式

### GET /users/{user_id}
- 入参(path)：user_id int
- 200：`{"user_id": int, "username": str, "resource": int, "pity": int, "created_at": "YYYY-MM-DD HH:MM:SS"}`
- 404：user 不存在
- 副作用：只读 MySQL 一行 + Redis `GET pity:{user_id}`（键缺失记 0）；不返回 `password`（盐与哈希都不出库）
- 因此该接口同样依赖 Redis 可用（见关键设计点 8）。把保底计数放在这里返回，是为了让前端在载入用户、赛季重置后都能拿到服务端真值，而不是沿用上一个用户或上一次抽卡的残留显示
- `created_at` 用 `isoformat(sep=" ", timespec="seconds")` 输出，避免 JSON 默认的 `T` 分隔符

### POST /gacha
- 入参(body)：user_id int；count int ∈ {1,10}
- 200：`{"user_id": int, "resource_left": int, "pity": int, "cards": [{"card_id","card_name","rarity"}...]}`
- 404：user 不存在；400：resource < count（资源不足，由原子扣减的 `rowcount=0` 判定）
- 副作用：条件式原子扣减 `UPDATE users SET resource = resource - count WHERE user_id = ? AND resource >= count`，`rowcount=0` 即回滚并返回 400；INSERT user_cards ×count；INSERT gacha_logs ×count；提交后更新 Redis `pity:{user_id}`——触发保底则 DEL 后 INCRBY 本批残留计数，未触发则 INCRBY count
- 事务：MySQL 部分单事务（扣资源+持卡+日志同生共死）；Redis INCR 置于 DB 提交之后——Redis 不参与 MySQL 事务，若先写 Redis 再回滚会留脏计数；保底事实源为 gacha_logs，Redis 计数丢失可回源重算
- `resource_left` 在扣减后、提交前读回（此时仍持有该行 X 锁，其他事务改不动），返回的是本次请求自己的余额；若等 `commit()` 后再读 ORM 属性，行锁已释放，读到的可能是别的事务写入的值——实测 5 个并发单抽（余额 10）时返回过 `5,6,7,8,8`，缺 9 重 8，尽管最终余额与发卡数都正确

### GET /cards/me
- 入参(query)：user_id int（MVP 无认证，user_id 走 query）
- 200：`{"cards": [{"card_id","card_name","rarity","power","count"}...]}`
- 404：user 不存在
- 副作用：只读；SELECT user_cards JOIN cards GROUP BY card_id 聚合 count

### POST /battle
- 入参(body)：user_a_id、user_b_id int；deck_a、deck_b list[int] 长度 1..6 且均为该用户持有
- 200：`{"battle_id": int, "winner_id": int|null, "score_delta": int}`
- 422：deck 长度不在 1..6（Pydantic 在进函数体前拦下）；404：user 不存在；400：a==b / 阵容内重复卡 / 阵容含非持有卡
- 结算：双方 deck 战力求和 × `uniform(0.9, 1.1)` 扰动，高者胜；胜者 `score_delta=25`，平局 `winner_id=null`、`score_delta=0`
- 副作用：INSERT battle_results；提交后 Redis ZINCRBY season:{season_id}:board winner_id += score_delta
- 事务：DB INSERT 单事务；Redis 置于提交后

### GET /leaderboard
- 入参(query)：user_id 可选（查自己排名）
- 200：`{"season_id": int, "top": [{"user_id","username","score"}...≤50], "my_rank": int|null}`
- 副作用：先查 DB 取 active season，再只读 Redis；ZREVRANGE WITHSCORES 0 49 取 Top50，ZREVRANK 取排名（+1 转为 1-based，未上榜为 null），username 用 HMGET 一次批量回填（避免 50 次 HGET 往返）；空榜时跳过 HMGET——该命令至少需要一个 field，否则报 wrong number of arguments
- 榜上只有胜者：`/battle` 仅对 winner 执行 ZINCRBY，败者与平局不写榜，因此从未胜出的用户既不在 `top` 里、`my_rank` 也为 null

### GET /cards
- 入参：无
- 200：`{"cards": [{"card_id","card_name","rarity","power","weight"}...], "source": "cache"|"db"}`
- 副作用：读 Redis `cards:pool:v1`；未命中回源 SELECT cards 并 SETEX 回填

### POST /seasons/reset
- 入参(body)：season_name str 1..64
- 201：`{"season_id": int, "season_name": str, "closed_season_id": int|null}`
- 409：season_name 已存在（UNIQUE `uk_season_name`）
- 副作用：旧 active 赛季置 closed；INSERT 新赛季；提交后 DEL 旧赛季排行榜 ZSET、SCAN 删除全部 `pity:*`
- 事务：MySQL 单事务（改旧 + 插新）；Redis 清理置于提交之后，避免提交失败却已删榜

## 缓存设计
| 对象 | key | TTL | 写入时机 | 失效时机 | 未命中回源 |
|---|---|---|---|---|---|
| 公共卡池 | `cards:pool:v1` | 3600s | 首次读 SETEX 回填 | 卡池变更时 DEL | SELECT cards |
| 用户名映射 | `user:names`（HASH） | 无 | register 时 HSET | 不失效 | HGET 未命中回源 users |
| 赛季排行榜 | `season:{season_id}:board`（ZSET） | 无 | battle 提交后 ZINCRBY | 赛季重置时 DEL | 不回源（Redis 为榜的事实源） |
| 保底计数 | `pity:{user_id}`（STRING） | 无 | gacha 提交后 INCRBY；触发保底 DEL 后 INCRBY 残留计数 | 赛季重置 DEL | 回源 gacha_logs 按 user 聚合重算 |

一致性策略：cache-aside，**先更 DB 再 DEL 缓存**。先删缓存再更 DB 会在并发读时把旧值回填；直接更新缓存在并发写时留脏值。TTL 3600 兜底防永久脏，卡池静态故长 TTL 命中率高。

排行榜用 ZSET 而非 MySQL `ORDER BY`：ZSET 插入 O(logN)、取 Top K O(logN+K)；MySQL 实时全表排序 O(N logN) 且随数据量线性恶化。
保底计数用 INCRBY 而非覆盖写 SET：INCRBY 单命令原子递增，不会抹掉并发请求写入的增量；SET 是覆盖写，两请求交错时后写者会用自己算出的旧值覆盖前者。

缓存收益实测：`python -m app.bench_cache`（数据访问层 MySQL SELECT vs Redis GET+反序列化各 200 次；HTTP `/cards` 未命中/命中各 20 次，未命中每轮先 DEL 且 DEL 不计入耗时）。一次完整运行的结果：

| 层 | 路径 | avg | p50 | p95 |
|---|---|---|---|---|
| 数据访问 | MySQL `SELECT cards` | 0.726ms | 0.516ms | 0.844ms |
| 数据访问 | Redis `GET` + `json.loads` | 0.254ms | 0.136ms | 0.229ms |
| HTTP | `/cards` 未命中（回源 DB + SETEX） | 3.525ms | 2.233ms | 6.286ms |
| HTTP | `/cards` 命中 | 1.386ms | 1.307ms | 1.854ms |

数据访问层 2.9x，HTTP 层 2.54x。测量条件与偏差来源：`cards` 仅 9 行（MySQL 侧被低估，行数增长后差距会拉大）；Redis 在 WSL2，每次往返跨 NAT 一跳（Redis 侧被高估）；HTTP 层收益被框架固定开销稀释，故低于数据访问层；重复运行数据访问层加速比在 2.9x~4.1x 间波动，p95 受单次抖动影响明显。脚本返回体带 `"source"` 字段用于自证：未命中轮全部为 `db`、命中轮全部为 `cache`，否则说明有请求走了非预期路径。

项目数据使用独立逻辑库（`.env` 的 `REDIS_DB`），与同一 Redis 实例上的其他数据隔离；`SCAN` 类清理（如赛季重置删 `pity:*`）只在项目库内进行。

## 关键设计点
1. 抽卡单事务：扣资源、写 user_cards、写 gacha_logs 三步同生共死，中途异常整体回滚；Redis 写在 DB 提交之后（Redis 不参与 MySQL 事务）
2. 排行榜用 Redis ZSET 而非 MySQL `ORDER BY`：ZSET 插入 O(logN)，MySQL 实时全表排序不可扩展
3. 保底计数用 INCRBY 而非覆盖写 SET：INCRBY 单命令原子，不会覆盖并发请求的增量；事实源为 gacha_logs——Redis 故障/丢失时按 user 聚合 gacha_logs 重算 pity，故保底不丢
4. 硬保底：`pity` 达阈值（`PITY_THRESHOLD`）的那一抽强制从最高稀有度池中随机，计数归零；阈值取低值便于观测触发
5. 已知局限：请求内先 GET `pity` 再于提交后 INCRBY，属"读-算-写"分离；同一用户并发抽卡时保底可能晚触发。修法为 Lua 脚本或 WATCH/MULTI 把检查与递增打包为原子操作
6. 资源扣减用条件式原子 UPDATE：`UPDATE users SET resource = resource - :n WHERE user_id = :id AND resource >= :n` 后判 `rowcount`。Python 侧 `user.resource -= n` 是"读-算-写"：并发请求各自读到同一余额、各自算出同一结果、各自写回绝对值，后写者覆盖前写者，表现为发了卡却少扣资源。判定条件写进 WHERE 后，扣减与校验由 InnoDB 在持行锁期间一次完成，并发下要么按序扣减成功，要么 `rowcount=0` 返回 400
   - 实测对照（5 个并发请求用 `threading.Barrier` 对齐起跑）：修复前，余额 10 的单抽场景发出 4 张卡而余额只降到 9，三个响应返回同一个 `resource_left=9`；十连场景另伴随 `(1213, Deadlock found)` 与 500。修复后，单抽场景 `resource_left` 为 9/8/7/6/5 各一次、余额 5、发卡 5；余额 3 时 3 成功 2 拒绝、余额停在 0 不为负；十连争抢 1 成功 4 拒绝、无死锁
7. 该 UPDATE 同时是事务的第一个写操作，锁获取顺序因此全局统一为 `users`(X) → `user_cards` → `gacha_logs`。修改前 ORM 在 `commit()` 时刷出语句，实际顺序是先插子表再 UPDATE 父表：子表 INSERT 的外键检查会在父行 `users` 上加 S 锁，随后父表 UPDATE 要 X 锁，两个并发事务各持 S 各等 X 即成环，InnoDB 回滚其一，报 `(1213, 'Deadlock found when trying to get lock')` 并冒泡成 500。`SHOW ENGINE INNODB STATUS` 的 LATEST DETECTED DEADLOCK 段可直接读到"双方均 hold `index PRIMARY of users` lock mode S、waiting lock_mode X"
8. 已知局限：Redis 不可达时 `/gacha`、`/cards`、`/leaderboard` 阻塞在客户端超时与重试上（`socket_connect_timeout=3`，4 次尝试约 12s），表现为长时间无响应而非快速失败，客户端先超时。修法为压缩超时并快速失败，或按保底事实源 `gacha_logs` 回源重算 pity，使 Redis 故障时抽卡仍可用（只损失缓存与榜单）

## 查询计划
`EXPLAIN` 取证，数据量：`cards` 9 行、`user_cards` 93 行、`gacha_logs` 93 行。

| 查询 | 命中索引 | type | Extra | 结论 |
|---|---|---|---|---|
| `gacha_logs WHERE user_id=? ORDER BY created_at DESC LIMIT 20` | `idx_user_time` | ref | `Backward index scan` | 复合索引同时服务过滤与排序，无 `Using filesort`；DESC 由反向扫描完成 |
| `users WHERE username=?` | `uk_username` | const | `Using index` | 唯一索引等值命中，直接定位一行 |
| `user_cards WHERE user_id=? GROUP BY card_id`（`idx_user` 时期） | `idx_user` | ref | `Using temporary` | 索引只给出 `user_id` 的顺序，分组要建临时表 |
| 同上（改 `idx_user_card(user_id, card_id)` 后） | `idx_user_card` | ref | `Using index` | 分组顺序取自索引第二列，且计数所需列全在索引内 → 覆盖扫描，临时表消失 |
| `/cards/me` 的 JOIN + GROUP BY（`idx_user` 时期） | `uc` 走 `card_id` | ref | `Using where`，rows 11，`filtered: 90.29` | `user_id` 是取行之后再过滤 |
| 同上（改索引后） | `uc` 走 `idx_user_card`，`key_len: 16` | ref | `Using index`，rows 7，`filtered: 100` | `ref: const, c.card_id` 表示两列都用上：`user_id` 由常量定位、`card_id` 由连接键定位；`key_len` 16 = 两个 BIGINT，证明不是只用最左前缀 |

两点判读：
- JOIN 查询仍以 `cards` 为驱动表（`type: ALL`，9 行）并保留 `Using temporary`。这是成本选择而非索引失效：卡池是常量级小表，全扫比走索引再回表便宜；该临时表规模由分组基数（卡池 9 行）决定，不随 `user_cards` 增长而恶化。`user_cards` 涨到优化器估算成本翻转时，驱动表会变为 `uc`
- 若要连这个临时表也消掉，可先在子查询里按 `uc.card_id` 聚合、再 JOIN `cards` 取名字（`card_id` 唯一，分组等价）；当前收益不抵可读性损失，未采用

索引变更需两处同步：`app/models.py` 供新库 `create_all`；已存在的库执行 `ALTER TABLE user_cards ADD INDEX idx_user_card (user_id, card_id), DROP INDEX idx_user`——`create_all` 不会修改已有表。`idx_user` 可删是因为复合索引的最左前缀已覆盖其全部用途。

## 测试
在仓库根目录运行 `pytest -q`（`pytest.ini` 设了 `pythonpath = .` 与 `testpaths = tests`，因此不必用 `python -m pytest` 借 CWD 补 sys.path）。

`tests/test_gacha.py` 覆盖 `app/gacha.py` 的两个纯函数，不依赖 `.env`、MySQL、Redis，clone 后即可运行：
- 概率：卡池权重合计 1000，按稀有度为 2%/18%/80%；固定 `random.seed` 后抽 20 万次，实测 2.001%/18.083%/79.916%。单卡断言用 5 倍标准差容差 `5*sqrt(p(1-p)/n)`——随机抖动不会误报，而权重失效（等权重时单卡约 11%）必被抓到
- 抽样：有放回（一批 10 抽内可重复），权重 0 的卡永不出现
- 保底：计数达阈值的那一抽强制从最高稀有度池随机且计数归零；未达阈值原样返回并累计；触发后同批残留计数继续累计（接口据此 DEL 后 INCRBY 残留值）；同一批内可多次触发（阈值 3、起始计数 2 时，10 抽在第 1/4/7/10 抽各触发一次）

当前 9 个用例全部通过。接口层测试（`fastapi.testclient` + 独立测试库）待补。

## 前端
`web/index.html` 单文件，无构建步骤、无外部依赖（不引 CDN，离线可用），由 `StaticFiles` 挂载在 `/`——挂载必须晚于所有 API 路由，否则 `/` 会吞掉 `/health` 等路径。

- 演示回路：注册 → 载入用户（`GET /users/{id}`，`user_id` 存 `localStorage`，刷新页面自动恢复）→ 抽卡（单抽/十连，显示保底计数）→ 我的卡牌点行组队（≤6 张）→ 载入对手并组队 → 开战 → 排行榜；另有卡池表（显示本次来源是 cache 还是 db）与赛季重置（`confirm()` 二次确认）
- 保底计数一律取服务端值：载入用户时来自 `GET /users/{id}` 的 `pity`，抽卡后来自 `/gacha` 响应的 `pity`，赛季重置后重新载入用户（该接口会 DEL 全部 `pity:*`）。不在前端自行推算，避免切换用户或重置后显示上一次的残留值
- 服务端返回值插入 `innerHTML` 前一律经 `esc()` 转义：用户名可由任意人注册、卡名来自数据库，都属不可信输入，不转义即存储型 XSS；日志区与纯文本区域用 `textContent`。已验证：注册用户名 `<img src=x onerror=alert(1)>`（`username` 上限 64 字符，容得下该载荷），页面按纯文本渲染、脚本不执行
- 前端在不满足条件时禁用按钮（未载入用户、卡组为空、超过 6 张）只是体验层，服务端仍是最终裁决：卡组长度越界 422、重复卡或含未持有卡 400
- 错误展示：非 2xx 解析 `detail`；422 的 `detail` 是数组，按 `loc: msg` 拼接显示，便于看出哪个字段不合法

## 启动步骤
```bash
source venv/Scripts/activate        # Git Bash；新终端均需执行
uvicorn app.main:app --reload       # 仓库根目录执行
```
- 静态页：http://127.0.0.1:8000
- Swagger 文档：http://127.0.0.1:8000/docs
- 性能测量用不带 `--reload` 的进程（`uvicorn app.main:app`）：`--reload` 会因目录内文件改动重启服务，中断测量请求
