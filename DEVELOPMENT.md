<!-- 公开镜像说明（由 tools/publish_public.py 生成，勿手改本文件） -->
> **本仓库只发布「代码 + 脱敏站点」。**
> 原始单据（65 份 PDF）、`st.db`、CSV 快照与完整性清单在**私有仓库 `ST-archive`**，需授权访问。
> 站点数字是真实仓位与损益，但已隐去姓名、银行账号、券商账号、IFUA/SID 与本机路径；
> 导出前由 `tools/redact_audit.py` 硬校验，命中任何一条即禁止发布。

# DEVELOPMENT.md — ST v5 开发说明

面向"下一次要改这个系统"的人（包括未来的我）。业务口径与页面说明看 [`README.md`](README.md)，数据文件清单看 [`data/README.md`](data/README.md)。

> **当前数字以 [`NUMBERS.md`](NUMBERS.md) 为准**（每日同步在导出静态站后自动生成）。本文件里带日期的金额是当时的推导记录，不再手工追新。

---

## 1. 系统是什么

一套**单一用户、本地优先**的个人投资台账 + 行情分析站，两个门面：

| 门面 | 内容 |
|---|---|
| 组合 | 三账户（富途 `futu_main` / 辉立新加坡 `poems_sg` / 辉立印尼 `poems_id`）、四市场（US / HK / ID / CN 参考）、权益与持仓、净值、对账、标的盈亏、历史台账 |
| 选股 | 代码/中文名搜索、单票基本面与 K 线、条件筛选、观察池、交易前模拟 |

两种运行形态：

1. **本地动态服务**（`http://127.0.0.1:8300`，FastAPI + SQLite，可写）——唯一真相源。
2. **静态只读快照**（`https://pljkt.github.io/ST/`）——`tools/export_static.py` 把 `/api/*` 的 GET 全量导出成 JSON，前端用 `static-shim.js` 拦截 `fetch` 改读快照；写操作在快照里被禁用。

技术栈刻意保持最小：Python 3 + FastAPI + SQLite（WAL）+ 原生 JS（无构建步骤）+ ECharts。不引入 ORM、不引入前端框架，改一个数字就能直接看到结果。

---

## 2. 目录结构

```
ST/
├─ server.py            uvicorn 启动入口（字符串 import，避免 reload 死循环）
├─ run.bat              Windows 双击启动（优先 uv，退化到 python）
├─ requirements.txt     fastapi / uvicorn / yfinance
├─ app/
│  ├─ config.py         市场表、账户定义、汇率兜底、交易所→市场映射、缓存 TTL
│  ├─ db.py             建表 + 连接 + 迁移（新增表/字段都加在这里，幂等）
│  ├─ seed.py           空库时把 analytics.json 拆成事实写入（账户/市场/骨架）
│  ├─ market.py         resolve / quote / history / search / fx_rates / fundamentals
│  ├─ portfolio.py      权益、持仓行、敞口权重、双口径合并
│  ├─ hygiene.py        数据体检三态（ok/flag/reject）
│  ├─ insights.py       时间线 / 偏好画像 / 风险清单 / 下一步动作
│  ├─ metrics.py        交易关键指标（总期 + 分账户 + 全历史分段对账）
│  ├─ futu_hist.py      富途 美股户/港股户（2022-01→2024-08）段盈亏：折算 + 口径说明
│  ├─ statement.py      富途资金明细 CSV 导入与现金对账（综合户）
│  ├─ poems.py          POEMS 印尼单据台账
│  ├─ poems_sg.py        POEMS 新加坡月结单台账
│  ├─ edit.py           持仓增改删 + 现金写入
│  ├─ discipline.py     交易纪律规则（2% 法则 / 集中度 / 空头 / 杠杆 ETF…）
│  ├─ risk.py           分市场盘面 / 逐仓止盈止损与概率 / 对冲 / 回本
│  ├─ screener.py       股票池、基本面预热、筛选、观察池
│  ├─ aliases.py        中文名 → 代码
│  └─ main.py           全部 FastAPI 路由 + 静态站点挂载
├─ web/                 index.html / style.css / app.js / echarts.min.js
├─ tools/
│  ├─ export_static.py  生成 docs/ 静态快照（199 个接口，写盘统一走脱敏出口）
│  ├─ static_shim.js    静态站的 fetch 适配层（会被复制进 docs/）
│  ├─ import_futu_hist.py 富途 美股户/港股户 成交+费用+美股户资金明细 五份 CSV → data/processed 两份数据集（带自校验）
│  ├─ update_close.py   拉持仓标的日线收盘写 daily_closes（可挂计划任务）
│  ├─ export_data_pack.py  st.db 每张表 → data/snapshot/*.csv + MANIFEST.json
│  ├─ manifest_data.py  data/ 全量 sha256 清单 → data/manifest.json
│  ├─ verify_data.py    一条命令复核 data/ 是否与清单一致（PASS/FAIL）
│  ├─ verify_evidence.py 复核 data/evidence/ 归档文件与 README 清单的 sha256
│  ├─ redact.py         脱敏核心：键级遮蔽 + 文本/文件名正则 + 发布前硬校验
│  ├─ redact_secrets.py **真实姓名/银行/券商账号字面量，只在私有库，永不发布**
│  ├─ redact_audit.py   发布门禁：扫 docs/，命中身份信息即退出码 1
│  └─ publish_public.py 生成公开镜像（代码 + 脱敏站点）并推送
├─ data/                原始单据 + 台账 + st.db + 快照 + 验收证据（**只在私有库 ST-archive**）
└─ docs/                脱敏后的静态快照（随公开库 ST 发布，GitHub Pages 源 = main:/docs）
```

**两个仓库的分工（2026-11 起）**

| 仓库 | 可见性 | 放什么 | 用途 |
|---|---|---|---|
| `PLJKT/ST-archive` | 私有 | 全部原始数据：65 份单据 PDF、转文本、`st.db`、`snapshot/*.csv`、`manifest.json`、`tools/redact_secrets.py` | 事实来源。改系统只依赖它，不必回券商门户/邮箱取证 |
| `PLJKT/ST` | 公开 | `app/` `web/` `tools/` `server.py` `docs/`（脱敏站点）、`data/universe.csv` | 代码展示 + 站点 `https://pljkt.github.io/ST/` |

公开库由 `tools/publish_public.py` 生成，**不是**手抄：它复制代码、清洗文档、剔除 `redact_secrets.py`、带上已脱敏的 `docs/`，最后对整份镜像再跑一次 `assert_clean`，命中即中止推送。

---

## 3. 数据模型（`app/db.py`）

SQLite，`data/st.db`，WAL 模式。**改表结构只改 `db.py` 里的 `SCHEMA`，全部 `CREATE ... IF NOT EXISTS`，重启即生效**。

| 表 | 作用 | 关键字段 / 口径 |
|---|---|---|
| `accounts` | 账户定义与状态 | `status`（active/closed）、`base_ccy`（记账币）、`settle_ccy`（结算币）、`margin_multiplier` |
| `markets` | 市场 | `code`(US/HK/ID/CN)、`tradable`（CN=0 仅参考） |
| `instruments` | 标的元数据 | `symbol`、`market_code`、`name`、`ccy` |
| `positions` | 当前持仓 | `qty`（空头为负）、`avg_cost`、`last_price`、`account_id`、`source`、`quality` |
| `closed_trades` | 平仓批次 | `qty`、`buy_price`、`sell_price`、`open_date`、`close_date`、`pnl_usd`、`realized_usd` |
| `trade_events` | 成交事件（无开平配对） | `side`、`price`、`qty`、`fee_usd`、`occurred_at` |
| `cash_balances` | 各账户现金 | `account_id`、`ccy`、`amount`、`as_of`、`source` |
| `cash_flows` | 券商逐笔资金流水 | `kind`（成交/股息/利息/出入金/迁移）、`amount`、`balance`、`occurred_at`、`ext_id` |
| `nav_points` | 净值曲线 | `as_of`、`nav_usd` |
| `recon_checks` | 对账条目 | `item`、`broker`、`ledger`、`diff`、`level` |
| `statement_files` | 已导入的单据文件 | `path`、`sha1`、`rows`、`imported_at` |
| `poems_trades` | POEMS 单据成交（归一化） | `account_id`、`trade_date`、`side`、`code`、`qty`、`price` |
| `poems_cashflows` | POEMS 现金流（分红/利息/税） | `kind`、`amount`、`ccy`、`occurred_at` |
| `poems_mf` | POEMS 货币基金期次 | `as_of`、`units`、`nav`、`value_idr` |
| `price_overrides` | 人工定价 | `symbol`、`market_code`、`price`、`reason`、`set_at` |
| `daily_closes` | 日收盘价 | `symbol`、`trade_date`、`close`、`source` |
| `quotes` / `fundamentals` / `fx_cache` | 行情缓存（可再生，不进 CSV 快照） | `fetched_at` 控制 TTL |
| `meta` | 派生摘要与迁移标记 | `poems_summary`、`poems_sg_summary`、`seeded_at`、数据版本 |

口径红线（改代码时不许破坏）：

1. `status='closed'` 的账户权益归零；`active` 一律"持仓市值 + 现金"。**不要把某个账户硬编码为 0**（曾经 POEMS SG 被这样写死过）。
2. 空头市值记负；权重分母是 `Σ|市值|`。
3. `quality='reject'` 的行不进任何合计；`flag` 保留并在界面标注。
4. 现金以券商流水/对账单期末为准，不用推算值覆盖。
5. 单据只有快照、没有流水时，**只记快照，不重建买入价与已实现盈亏**，并在界面上用 warn chip 说明。

---

## 4. 数据流水线

三条来源，三种处理方式，互不合并账户。

### 4.1 辉立印尼（62 份 PDF）

```
data/source/poems_id/*.pdf
  └ pypdf → data/raw/poems_txt/*.txt
      └ 解析（印尼 1.570.092,94 与英文 12,345.67 双数制；成交确认的价格粘在公司名末尾，从尾部正则抓；
         同一 REF# 多行按 (ref, side, code) 聚合，手续费按成交额分摊）
          └ FIFO 平仓 + 现金 + 基金期次 → data/processed/poems.json
              └ POST /api/poems/import → poems_trades / poems_cashflows / poems_mf / positions / closed_trades
```

### 4.2 辉立新加坡（2 期月结单 + 1 份股息税单）

```
data/source/poems_sg/*.pdf → data/raw/poems_sg_txt/*.txt
  └ 人工核对六列数字 → data/processed/poems_sg.json（快照 / 股息 / 退税 / 6 条 checks）
      └ POST /api/poems/sg/import → positions(psg_SQQQ, psg_MMF) + cash_balances(USD) +
        price_overrides(PHILLIPMMF.SG) + accounts.status='active'
```

SG 只有 2 期快照、中间成交流水缺失，所以**不生成 `closed_trades`**，`realized` 继续用 2020–2022 台账的 6,662.84，并在 `metrics.py` 里带 `return_basis` 标签说明口径。

### 4.3 富途（美股+港股）：一个号，两段历史

```
data/source/futu/
  ├─ 历史成交-美股融资融券账户(美股户)-20200101-20241231.csv   318,239 B / 4,200 行 / sha1 e8885ca549f12f21dc5c3b11175a64ed1f46911e
  ├─ 历史订单费用-美股融资融券账户(美股户)-20200101-20241231.csv 665,989 B / 3,550 行 / sha1 725410b1984fe54c340d1fd849cf7cb347aaade7
  ├─ 历史成交-港股融资融券账户(港股户)-20200101-20241231.csv    32,471 B /   362 行 / sha1 9d45df08561dbe560bfa9beeb08ce0fcc72cc54f
  ├─ 历史订单费用-港股融资融券账户(港股户)-20200101-20241231.csv 124,040 B /   616 行 / sha1 d7d1154e2a6ca93442b9db54c8d2405b02c64d7b
  ├─ 资金明细-美股融资融券账户(美股户)-20261111-075440.csv        1,921 B /    24 笔 / sha1 5964130563209e6c63683dff0326799d85dc48a1
  └─ 资金明细-保证金综合账户(综合户)-20261108-073230.csv        108,375 B / 1,115 行
       │
       ├ tools/import_futu_hist.py → data/processed/futu_hist_trades.csv（4,562 笔逐笔成交，审计用）
       │                          → data/processed/futu_hist_2022_2024.json（段汇总 + 校验 + 证据）
       ├ statement.import_file()  → cash_flows（综合户，幂等 id = sha1 前 16 位）+ 用末笔余额改写现金
       └ metrics.key_metrics()    → 分段对账拆成「美股户/港股户 段」+「综合户 段」两行
```

文件名写 `20200101-20241231`，**实际成交从 2022 年开始**：美股首笔 2022-04-12 13:02:41，港股首笔 2022-01-13 11:04:52，末端分别到 2024-08-02 12:38:33 与 2024-08-01 11:08:28。2020-01 → 2022-01 仍只属于 POEMS SG 旧户。

上面 5 个 sha1 都按「`utf-8-sig` 去 BOM + CRLF→LF 归一化后的文本」取（`import_futu_hist.py::sha1()` 与 `data/manifest.json` 同口径）——`core.autocrlf=true` 会在另一台机器 checkout 时改写换行，按原始字节哈希会对不上；`bytes` 也按同口径记录（原始字节数 − CRLF 增量），否则同一份文件在两台机器上大小不同。

**美股户 出入金明细（2026-11-11 补）**：24 笔、全 USD、2021-04-19 21:30:11 → 2024-06-04 20:52:03；银行转存 15 笔 +93,300.00、出金退款 1 笔 +2,000.00、银行转取 8 笔 −51,800.02 → **净入金 +41,499.98**（2021 +9,499.98 / 2022 +49,300.00 / 2023 −13,300.00 / 2024 −4,000.00）。交叉验证：净入金 + 美股净现金流 −29,501.88 − 费用 7,203.25 = **4,794.85** 推定期末现金，与成交表自洽。

成交量：美股 4,200 行（2022:1,654 / 2023:1,847 / 2024:699），港股 362 行（2022:56 / 2023:214 / 2024:92）。

| 段 | 成交笔数 | 成交额 | 净现金流 | 交易费用 |
|---|---|---|---|---|
| 美股 美股户 | 4,200 | USD 35,695,338.86 | USD −29,501.88 | USD 7,203.25（佣金 2,932.22 / 平台 2,975.33 / 交收 1,120.55 / 证监会规费 145.07 / 交易活动费 30.08） |
| 港股 港股户 | 362 | HKD 19,572,765.00 | HKD −113,731.00 | HKD 40,347.15（佣金 5,899.51 / 平台 4,230.00 / 印花税 23,768.00 / 借券印花税 3,966.00 / 交易费 1,065.43 / 交收 832.48 / 证监会征费 528.50 / 财汇局 29.23 / 系统费 28.00） |

订单费用表：美股 3,550 条（全部成交 1,861 / 已撤单 1,646 / 部成已撤 28 / 下单失败 15），港股 616 条（全部成交 279 / 已撤单 331 / 部成已撤 3 / 下单失败 3）。撤单与失败不收费用，所以费用合计只来自已成交订单。

**自校验**：`成交金额 = 成交数量 × 成交价格`，4,562 行全部成立（0 行不符），`import_futu_hist.py` 发现不符会 `exit 1`。方向只有 `买入 / 卖出 / 卖空`（美股）与 `买入 / 卖出`（港股）——**美股的「买入」同时充当建多与平空**，所以净持仓不可信，只有现金流向可信。

**归因更正（旧版写错，本轮已改）**：综合户 在 2024-08-03 收到的「资产迁移」不是从 POEMS 转入，而是同一富途号内部的子账户升级。

- 美股户 末笔成交 2024-08-02 12:38、港股户 末笔 2024-08-01 11:08，综合户 恰好接在 08-03 收到 USD +27,902.71 / HKD −42,208.44；
- 迁移过来的持仓在 综合户 侧对得上：01519 的 8,000 股于 08-05 13:20 买入 −11,960 HKD、13:40 卖出 +59,100 HKD（当日清仓）；AVGO 的 −10 股空头于 08-05 12:55 被 10 股买入 −1,300.30 平掉。

`app/config.py::ACCOUNTS["futu_main"]` 与 `accounts` 表的 note 已同步改为「2022-01-13 起融资融券子账户 美股户/港股户，2024-08-03 内部升级为保证金综合账户 综合户」，`opened_at` 由 `2024-08-03` 改为 `2022-01-13`。

**2022-01→2024-08 段盈亏怎么算（口径 A，warn）**：

```
净现金流（买入为负 / 卖出·卖空为正）
  − 交易费用（完整费用表，含已撤单订单的 0 费用行）
  + 迁移日结转出去的持仓按次日成交价计值（01519 +59,120 HKD、AVGO −1,300.30 USD，折 USD 6,235.9）
= 美股 −29,501.88 − 7,203.25 = −36,705.13
  港股 (−113,731.00 − 40,347.15) × 0.12751 = −19,651.4
  结转持仓 +6,235.9
  → 段合计 −3,266.5 USD
```

**AMAT 394 股：已转出本账本（不计损益）**

- 92 条成交全部集中在 2022-04-12 → 2023-03-03，之后一笔都没有；费用表里 2023-09-14 还有一张未成交订单，再往后彻底安静；
- 2024-08-03 的「资产迁移」在 综合户 只有 **4 笔现金**（USD +18,865.01 / +25,696.42、HKD −17,141.59 / −25,080.84），**没有任何证券转入行**；综合户 全库 26 个代码里没有 AMAT；
- 证券转仓不产生现金流水，所以两份导出和 综合户 流水都看不到它——与「转出、不可能遗失」一致。

因此按 **原值移出** 处理：成本 46,843.49 既不算亏损、也不算资产，本段 −3,266.5 即最终数（不再保留「若灭失则 −50,110」的备选口径）。若日后在别的账户找到这 394 股，应作为独立持仓补进那个账户，不回填这里。

这一段为什么仍是 `warn`：**港股户（港股）还没有出入金导出**。美股户（美股）2026-11-11 已补齐 24 笔，warn 的理由从「两份都没有」收窄为「港股侧没有」。合并段盈亏依旧是推导值（净现金流 − 费用 + 结转持仓计值），不含融资利息与股息，所以不升 `ok`。

**资金明细里的两处未定案（不据此改任何数字）**：

1. 「余额」不像纯现金：2022-03-28 转入 3,500 后余额 68,859.59、2022-05-09 转入 9,600 后余额竟是 −13,751.25、2024-06-04 取出 4,000 后 29,132.18——相邻两笔之间差额剧烈跳动，而导出首笔美股成交是 2022-04-12，2021-04→2022-04 余额从 3,000 涨到 68,860 却没有任何买单；
2. 由此推：要么该期间的成交不在导出里（美股 4,200 行像是导出的行数上限），要么「余额」含持仓/购买力而不是纯现金。两种解释都只能靠补导出（2021-04→2022-04 的成交，或按年分段重导）才能定案。

综合户 这一段的口径与修正：

2026-11-11 定的取舍：**全历史按「亏损更大」的券商资金口径统计**——综合户 段只用期末现金 − 净外部投入，不把在手持仓算成资产。现值口径保留为脚注与交叉校验基线。

| 口径 | 含义 | 富途 综合户 段 | 用途 |
|---|---|---|---|
| 券商资金口径 | 期末现金 28,808.21 − 净外部投入 50,000.1 | **−21,191.9** | **界面主口径**（全历史分段对账第 4 行） |
| 券商总盈亏（含在手持仓） | 期末现金 + 持仓 8,994.85 −（净投入 50,000.1 + 随迁持仓 6,235.5） | −18,432.6 | 现值口径，脚注与交叉校验 |
| 券商总盈亏（旧算法，未计随迁持仓） | 同上但不加 6,235.5 | −12,197.1 | 已废弃，仅留档 |
| 台账 FIFO 已实现 | 232 条平仓事件 | −15,918.3 | 台账侧对照 |

两套口径相差 2,759.3 = 在手持仓 8,994.85 − 随迁证券 6,235.5。取更负的那个，等于**假设持仓归零**，天然低估持仓价值；这是用户明确选定的保守口径，界面上必须写明「券商资金口径（不含在手持仓）」。

**为什么要算那 6,235.5**：迁移只把现金记成入账（USD +27,902.71、HKD −42,208.44 折 −5,382，净 +22,523），但 01519 8,000 股与 AVGO −10 股是资产、不是入金。不把它们的价值计入投入，综合户 段盈亏就会高估同样一笔钱。这是**现值口径**才需要的修正；券商资金口径只看现金，天然不含随迁证券，也不含在手持仓。

四个数不可互换；界面逐条标"凭证完整 / 口径注意 / 对不上"。

四个数不可互换；界面逐条标"凭证完整 / 口径注意 / 对不上"。

### 4.4 全历史分段对账（2020-02 → 2026-11）

前置口径：**三个账户各自独立结算，账户之间从未互转资金或持仓**，所有入金都来自个人储蓄。富途 2024-08-03 的「资产迁移」是同一富途号内部的子账户升级（见 4.3），既不是 POEMS 转入，也不是外部入金。

| 期间 | 账户 | USD | 级别 | 锚点 |
|---|---|---|---|---|
| 2020-02 → 2022-01 | POEMS SG 旧户 已实现 | +6,662.84 | ok | 初始入金 23,110 → 平仓后权益 29,772.84（158 笔平仓） |
| 2022-01 | POEMS SG 旧户 浮亏 | −4,767.29 | ok | 期末 6 只遗留仓按 2022-01-27 价计的账面浮亏 |
| 2022-01 → 2024-08 | **富途 美股户/港股户** | **−3,265.9** | warn | 4,562 笔成交净现金流 − 费用 + 结转持仓计值；美股户 出入金 24 笔仅作交叉验证（推定期末现金 4,794.85）；AMAT 394 股按「已转出」原值移出 |
| 2024-08 → 2026-11 | 富途 综合户 | **−21,191.9** | ok | 期末现金 28,808.21 − 净投入 50,000.1（券商资金口径，不含在手持仓 8,994.85） |
| 2025-11 → 2026-11 | POEMS SG 新户 | −4,882.2 | warn | 首见余额 895.69 + 买入成本 − 现值（无月结单，重估随行情浮动） |
| 2026-03 → 2026-11 | POEMS ID | +182.0 | ok | 现值 + PGAS 回款 − 净投入 |
| **合计（全历史 · 券商资金口径）** | | **−27,262.5** | | 同段改用现值口径为 −24,503.2，差 2,759.3 |

（表中数字取 2026-11-10 快照；现值部分随行情与汇率浮动，每次重算会小幅变化。）

**2026-11-12 复核后的账户行口径（以此为准，上表只作四段推导记录）**：美股户/港股户 −3,267.9、综合户 −21,191.1 → 富途合计 −24,458.9；SG 旧户 +6,662.8 / 2022-01 浮亏 −4,767.3 / 新户 −5,378.9 → SG 合计 −3,483.3；ID +192.5；**三账户合计 −27,749.7（现值口径 −24,991.5，差 2,758.2）**。三个小差异都能定位到报价/汇率，不是口径改动：段一 −3,265.9→−3,267.9 来自随迁证券（01519 8,000 股 + AVGO −10 股）按 2024-08-05 成交价折算，`carried_usd` 6,235.5→6,236.8；SG 新户 −4,882.2→−5,378.9 来自 SQQQ 现值下行（公式未变：现值 −（首见余额 895.69 + 持仓成本 11,513.01））；ID +182.0→+192.5 来自 IDR 汇率与 PGAS 估值。

交叉校验：累计投入 98,265.5（净外部投入 50,000.1 + 随迁持仓 6,235.5 + SG 旧户 23,110 + SG 新户 12,408.7 + ID 6,523.1）vs 已退出 25,005.6 + 现值 52,022.8 = −21,237.2，与「综合户 起」小计 −21,237.2 **差 0.00**。

这条 0.00 是改口径时的护栏：`chk` 里的现值含在手持仓市值，所以 `chk_base` 必须继续用**现值口径**（−24,503.2）。如果把 `chk_base` 也换成券商资金口径，差值会凭空多出「在手持仓 − 随迁证券」= 2,759.3，恒等式就假了。2022-01→2024-08 段不在这个校验里——港股户 仍无出入金、美股户 只有美股侧 24 笔，段盈亏只能由数据集自身推导（段初为零、段末 = 结转持仓）。

**"亏了 5 万"的来源已定位**：旧仪表盘 2026-09-24 的「回本缺口 49,293.65」= 本金 66,062.97 − 权益 16,769.32。拆开看：

- 富途那 42,952.97 **正好等于 9-24 时点的净投入**（存入 34,676.90 + 开户入账 22,468.37 − 取出 7,200 − 10-06 才到的 6,992.30），不是重复计价；
- 本金里还加了 SG 旧户 23,110，但减去的 16,769.32 只是富途一户的权益；
- SG 新户（投入 1.24 万）与 ID（0.65 万）的投入和权益都没进这条式子。

所以那 49,293.65 是「多账户本金对单账户权益」的混合口径。补齐 2022-2024 富途段、并按用户要求取「亏损更大」的券商资金口径之后，全历史是 **−27,262.5**，与「约 −5 万」的差额从 −35,632 收窄到 **−22,737.5**。AMAT 394 股已按「转出」原值移出，不再进入任何备选口径。**结论：方向一致（确实在亏），量级对不上——记忆是方向，不是账。**

**2026-11-12 用户确认这条记忆的口径**：−5 万 不是任何一张报表算出来的数，而是「所有账户已实现亏损 + 在手持仓浮亏」加起来的**总体感觉**，只作统计方向、不作凭证。界面分段对账第 8 行据此改写为「你的记忆 · 约 −5 万（全部账户已实现 + 浮亏的总体感觉）」，note 同时给出两个差：对全历史账面 −22,737.60、对现值口径（含在手持仓）−25,497.03；并说明账面能逐笔对上的是上表各段、差额来自记忆本身的粗估而不是漏账。旧仪表盘那条 49,293.65 的混合口径只在本文留作历史，不再是这条记忆的出典。

覆盖边界（界面 `coverage` 同步展示）：已覆盖富途 美股户/港股户 的 4,562 笔成交 + 4,166 条订单费用 + 美股户 的 24 笔出入金、综合户 的 555 笔成交与全部流水、POEMS ID 62 份单据、SG 两期月结单 + 旧户台账；未覆盖 2019 及以前；港股户 仍无出入金（段盈亏为推导值，warn）；AMAT 394 股已按「转出」处理；PGAS 2026-10 的三笔卖出确认已在库，回款并入 11-06 现金锚点。

### 4.5 交易行为分阶段画像（`app/story.py` → `GET /api/story` → 分析页时间线）

把「交易时间 / 频率 / 交易量 / 结果」四个维度按阶段重排。**阶段边界取月度活跃度的自然断点，不按自然年硬切**：2022-04 美股开闸（单月 361 笔）、2022-05 峰值 484 笔、2022-08 掉到 14 笔/2 个标的（第一次收手）、2023-06 与 07 连续两月 3/8 笔（第二次长歇手）、2024-07 单月 327 笔（迁移前冲量）、2024-09 起 0–12 笔（休眠）、2025-04 单月 182 笔（唯一回场）、2026-02 起 POEMS ID 上线（小额分散）。断点定义写在 `story.PHASES` 里，改边界只改这张表。

数据源（全部在库内，换机可复算，不依赖本地原始 CSV 以外的任何东西）：

| 段 | 成交 | 费用 | 已实现 |
|---|---|---|---|
| 2022-01→2024-08 富途 美股户/港股户 | `data/processed/futu_hist_trades.csv` | `data/source/futu/历史订单费用-*.csv`（按「下单时间」落月，只计已成交订单） | 无逐笔平仓台账 → 整段口径，不给阶段值 |
| 2024-08→2026-11 富途 综合户 | `st.db` `cash_flows` 含「成交」的行 | `cash_flows` 的「买入费用 / 卖出费用」（不含融券费） | `trade_events` 232 条 |
| 2026-02→2026-11 POEMS ID | `data/processed/poems.json` `trades` 56 | 成交单 `fee` | `closed_lots` 29 |
| 2020-03→2022-01 POEMS SG 旧户 | 无逐笔成交 → 267 条平仓批次 | `closed_trades.fee` | 取分段对账口径 `+6,662.84`（`meta.st_numbers.life_recon`），与 `metrics` 同源 |

口径：

- 金额统一折 USD，汇率取 `market.fx_rates()`（与 `metrics` 同一套；取不到才用 HKD 0.1282 / SGD 0.74 / IDR 0.000064 兜底）。IDR、SGD 金额随当日汇率小幅浮动，**USD 段不受影响**。
- `trades` = 券商成交行条数（同一订单可能分多笔成交），不是下单次数；SG 旧户单独用 `trades_kind="平仓批次"` 标注。
- `avg_ticket_usd` = 成交额 / 成交笔数；SG 旧户按批次买入成本估算。
- `fee_bp` = 交易费用 / 成交额 × 10000，只算佣金类（不含融资利息、融券费、股息税）。
- `win_rate` / `hold_median` 只在有逐笔平仓来源的阶段给值（SG 旧户 / 综合户 平仓事件 / ID 批次）；其余显式 `null`，前端显示「阶段盈亏不可细分」，**不用插值糊上去**。
- SG 旧户 267 条批次里 24 条 `quality=reject`：盈亏仍按分段对账口径计，行为指标（胜率、持有、费用率）只用 243 条可算批次。

**阶段盈亏 ≠ 全历史**：时间线里的已实现只统计能逐笔归因的三段（休眠 −7,918.81、回场 −5,682.35、印尼 −1,581.93，加 SG 旧户 +6,662.84），合计 −8,520；全历史 −27,262 还含 美股户/港股户 整段 −3,265、SG 新户 −4,882 与在手持仓浮亏 8,994.85。两个数不可互相替代，界面上分别标注「阶段」与「全历史」。





---

## 5. 模块职责速查

| 模块 | 入口函数 | 输出到界面哪里 |
|---|---|---|
| `portfolio.py` | `overview()` / `positions()` | 组合页 KPI、持仓表、市场分布 |
| `metrics.py` | `metrics()` | 分析页「交易关键指标」+ 三张账户卡 |
| `insights.py` | `timeline()` / `profile()` / `risks()` / `position_advice()` | 分析页时间线、画像、风险、下一步动作 |
| `story.py` | `build()` | 分析页「交易历程 · 风格时间线」（8 阶段卡片 + 月度节奏图） |
| `hygiene.py` | `summary()` / `apply()` | 分析页「数据体检」 |
| `statement.py` | `summary()` / `rows()` / `import_file()` | 富途资金去向、流水明细 |
| `poems.py` | `payload()` / `import_all()` | 分析页「POEMS 印尼账户台账」 |
| `poems_sg.py` | `payload()` / `import_all()` | 分析页「POEMS 新加坡账户台账」 |
| `discipline.py` | `evaluate()` | 风控页纪律条 |
| `risk.py` | `payload()` | 风控页盘面 / 逐仓止盈止损 / 对冲 / 回本 |
| `screener.py` | `screen()` / `warm()` | 选股页 |

---

## 6. API 契约

全部 GET 都是**幂等只读**，可以任意被静态导出；写操作只有 POST/PUT/DELETE，见 `app/main.py`。

| 分组 | 端点 |
|---|---|
| 基础 | `/api/health`、`/api/health/verify`、`/api/markets`、`/api/accounts`、`/api/meta` |
| 组合 | `/api/overview?account=&base=`、`/api/positions`、`/api/positions/legacy`、`/api/nav`、`/api/recon`、`/api/symbols`、`/api/trades` |
| 行情 | `/api/quote`、`/api/history`、`/api/info`、`/api/search`、`/api/universe` |
| 选股 | `/api/screen`、`/api/screen/warm`（POST）、`/api/screen/warm/status`、`/api/screen/export.csv`、`/api/watchlist*`、`/api/simulate` |
| 治理 | `/api/hygiene`、`/api/hygiene/apply`（POST）、`/api/insights`、`/api/discipline`、`/api/risk` |
| 单据 | `/api/statement`、`/api/statement/rows`、`/api/statement/import`（POST）、`/api/poems`、`/api/poems/import`（POST）、`/api/poems/sg`、`/api/poems/sg/import`（POST） |
| 指标 | `/api/metrics`、`/api/story` |
| 定价 | `/api/prices/manual`（GET/POST/DELETE）、`/api/prices/refresh`（POST）、`/api/prices/closes` |
| 编辑 | `/api/positions`（POST/PUT/DELETE）、`/api/cash`（POST）、`/api/positions/check`（POST） |

契约约定：

- 所有金额字段带 `_usd` 后缀表示已折算到 USD；原始币种金额保留原字段。
- 返回里的 `tags` 是界面 chip 的直接来源：`{k, v}`，`k` 含「缺/断档/差异」时前端自动渲染成 warn 色。
- `return_basis` 必须写明回报率的资金口径（如 `2020–2022 台账口径（2026 期无成交单据）`），前端只做展示，不猜口径。
- `checks` 是对账结论：`{ok: bool, text}`，warn 项也要输出，不允许静默吞掉差异。

---

## 7. 行情与定价（四层）

优先级：**人工定价 `price_overrides` > 实时报价（5 分钟缓存）> 最近收盘 `daily_closes` > 台账价**。每行都带来源标签（`手动价` / `◐ 5m` / `收盘价` / `台账价`）。

- Yahoo 没有的代码：`PHILLIPMMF.SG`、`PHILLIPMMF.JK`（404 Quote not found），必须走人工价，别指望实时价。
- 收盘价落库：`tools/update_close.py`，挂计划任务即可（`schtasks /create ... /sc daily /st 06:30`）。
- 汇率来自 Yahoo（`fx_cache` 兜底），账户 `base_ccy` 与 `settle_ccy` 不同时先按结算币记账再折算。

---

## 8. 静态快照与发布

```powershell
# 1) 服务必须在听（8300）
uv run --with fastapi --with uvicorn --with yfinance python tools\export_static.py --universe-limit 65
#    → docs/（199 个接口 / 约 3–4 分钟）；失败清单会在末尾打印，正常应为「失败 0 个」
```

快照机制：`docs/data/index.json` 把「规范化后的接口 key」映射到内容哈希文件 `data/<sha1>.json`；`static-shim.js` 拦截 `fetch('/api/...')` 查表并带上 `?v=<时间戳>` 取回，从而绕过 CDN 缓存。`export_static.py` 会同步清掉不再被映射的旧哈希文件（`docs/data` 文件数应等于接口数 + 1）。

发布到 GitHub Pages（公开库 `PLJKT/ST`，Pages 源 = `main` `/docs`）：

```powershell
# 0) 服务在听（8300），先把 docs/ 重导一次
uv run --with fastapi --with uvicorn --with yfinance python tools\export_static.py --universe-limit 65

# 1) 门禁：必须 PASS 才能往下走（命中姓名/银行/券商账号/本地路径即退出码 1）
python tools\redact_audit.py

# 2) 生成公开镜像 + 推送（内部已再做一次整镜像校验）
python tools\publish_public.py --push
```

`publish_public.py` 会：复制 `app/ web/ tools/ docs/` 与根文件 → 清洗 README/DEVELOPMENT（账号写法转「SG 账户 / ID 账户 / 富途账户」、Windows 路径转 `<local>`）→ 剔除 `tools/redact_secrets.py` → `data/` 只留 `universe.csv` + 说明 → 写公开版 `.gitignore` → 整份镜像 `assert_clean` → `git init/add/commit/push` 到 `PLJKT/ST`。

凭据走 `GIT_ASKPASS`（`@echo off` + `gh auth token`），并加 `-c credential.helper= -c credential.username=x-access-token`，否则 HTTPS 推送会静默挂起。

线上验收套路：打开 `https://pljkt.github.io/ST/?v=<新值>#analysis`（hash 只切 tab，不刷新数据；用 `?v=` 强制换 URL 才能拿到新快照），点 tab 后等 3–9 秒再读 DOM。

### 8.1 脱敏规则与发布门禁

| 层 | 处理 |
|---|---|
| 键级（`KEY_BLOCK`） | `holder` `held_by` `acct_no` `account_no` `poems_id` `sid` `rdn` `ifua` `tax_id` `npwp` `email` `phone` `address`… → 一律 `***` |
| 键级（`KEY_PATH`） | `db` 固定写 `data/st.db`；`path/file/filename/files/source_file/source_files/dir` → 只留 basename 再 scrub |
| 文本级 | 姓名/银行/券商账号/IFUA/SID/用户名 → 按字面量替换；`<local> → `<local>`；`BCA 数字` → `BCA ***`；邮箱 → `***@***`；印尼手机号 → `***` |
| 文件名级 | 成交确认文件名里的账号段 → `***`（账户尾号只按独立数字替换，避免误伤金额） |
| 不脱敏 | **金额、股数、收益率、持仓权重**（用户明确选择公开真实仓位） |

- 真实字面量只写 `tools/redact_secrets.py`（私有库），`redact.py` 用 try-import：公开镜像里没有该文件，脱敏器仍可运行但列表为空 —— 这是刻意的，脱敏只在私有库执行。
- `redact_audit.py` 是硬门禁：`docs/` 里出现姓名/银行账号/券商账号/用户名/`[A-Za-z]:\Users`/邮箱即 FAIL；GitHub 自己的 `@users.noreply.github.com` 白名单放行。
- 改完脱敏规则要**重导 + 重审**，不要只改代码不重导：`export_static.py` 是所有 JSON 的唯一出口。
- 别在 `web/index.html`、`app/*.py` 注释里写真实账号（曾经写过，被门禁抓了两次）；界面标签用「POEMS SG · USD 结算」这类描述。

### 8.2 账户口径（2026-11-12 定稿：一个账户一行）

三个券商账户**各自独立结算**，从未互转资金或持仓，入金全部来自个人储蓄。页面上的任何汇总都必须落到这三行之一，**不允许把不同账户、不同口径的数字相加当「总数」**。

| 账户 | 页面名 | 覆盖范围 | 口径 |
|---|---|---|---|
| `futu_main` | 富途（主账号） | 一个富途号的全部时期、全部币种：美股户（美股融资户）+ 港股户（港股融资户）+ 综合户（保证金综合户） | 券商 App 同口径：期末权益（券商总资产）− 全历史净外部投入 − 汇率波动；迁移不计入净投入（2026-12-05 校正） |
| `poems_sg` | POEMS SG（次账号） | 只含 POEMS Singapore：旧户 2020-02→2022-01 + 新户 2025-11→至今 | 旧户已实现 − 2022-01 浮亏 + 新户资金口径 |
| `poems_id` | POEMS ID（本地账号） | 只含 POEMS Indonesia 2026-03→至今 | 现值 + PGAS 回款 − 净投入（IDR 折 USD） |
| 合计 | — | 三账户相加 | 只作总览；**具体数值见 `NUMBERS.md`**（2026-11-12 定稿时为 −27,750.01，2026-12-05 富途口径校正后变为 −34,5xx 量级） |

规则（改 `app/metrics.py` / `web/app.js` 前先读这一段）：

1. **账户合计行 = 账户内各段之和**。段（美股户/港股户、综合户、SG 旧户/新户）只是该账户的子行，不能并列成「第二、第三个账户」。`pnl_bridge.groups` 是唯一结构，`rows` 只是给它拍平的兼容副本。
2. **不再出现「已实现盈亏」总览。** 富途只有 综合户 的平仓事件（FIFO）、SG 只有旧户台账汇总、ID 只有平仓批次，三种口径不可相加。账户卡上是「全历史累计」，`已实现` 只作为账户内的一行对照并标明口径。
3. **跨账户数字不得写进同一个等式。** 综合户 的交叉校验只用富途自己的数（现金 + 持仓 − 净投入 − 随迁证券）；SG/ID 的投入不进富途的校验式。旧版 `in_total` 把 `sg_start + sg_new_invest + ID net_external` 并进富途校验，已删除。
4. **事件计数按账户过滤。** `_cash_recon` 的 `ledger_event_count` 只数 `futu_main`（此前没加账户条件，把 SG/ID 平仓批次也算进「555 券商成交 vs 台账事件」的分母）。
5. **「资金去向」「券商流水核对」只属于富途 综合户**，面板标题和每一行都带账户前缀；SG/ID 没有券商资金流水导出（只有月结单/对账单），不参与这两块。
6. **富途 2024-08-03 的「资产迁移」是同号内部子账户升级**（美股户/港股户 → 综合户），不是从 POEMS 转入，也不是外部入金；口径上它剔除在 `net_external` 之外，随迁证券按次日价计入投入。迁移现金按**全量净额**（USD 进项 + 港元负债腿，按汇率折算），见 8.3。
7. **口径选择**：全历史合计取「亏损更大」的券商资金口径（综合户 段不含在手持仓 8,994.85），现值口径只作脚注。
8. **时间线的账户 chip 用「账户·子号」**（`富途·美股户/港股户`、`富途·综合户`、`POEMS SG·旧户`），由 `app/story.py` 的 `_acct_name/_acct_sub` 收敛，避免读成四个账户。

改口径必须同时改三处：`app/metrics.py`（数值与说明）、`web/app.js`（Hero/账户卡/对账表/瀑布图）、`data/st_numbers.json` 的 `life_recon`（若涉及期初期末锚点），然后重导 `docs/` 并跑 `redact_audit.py`。

### 8.3 富途 OpenAPI 直连（2026-11-16 接入，只读）

**目的**：不再靠手工导「资金明细」CSV，改成接口增量拉取，把 综合户 段的流水断档自动补齐。

| 项目 | 值 |
|---|---|
| 认证 | OAuth 2.1 + PKCE，scope 只有 `trade:read`（无写权限） |
| 凭据位置 | `<local> Git 仓库之外**，绝不入库） |
| 客户端 | `client_id 3be216b3-…`（`/oauth2/register` 注册，回调 `http://localhost:60355/callback`） |
| 采集器 | `tools/futu_collect.py`：`--check` 只看；`--days N` 或 `--since YYYY-MM-DD` 回补 |
| 落盘 | `data/futu_api/latest.json` + 时间戳副本（只进私有库；`docs/` 导出时不含原始流水） |
| token 寿命 | `access_token` 2 小时（采集器自动刷新）；`refresh_token` 默认 14 天，过期需重新走一次浏览器授权 |

账户侧事实（接口实测，可作为口径依据）：

1. 授权到两个业务账户 `…084369`（尾号 2025，无资产）与 `…871114`（尾号 5882），**共用综合账户卡号尾号 综合户** —— 券商侧证据支持 8.2 第 6 条：美股户/港股户 → 综合户 是同号内部升级。
2. 2024-08-01 起资金流水可全量回溯（首次拉取 1,156 行 / 58 页），**2024-08-05 之前没有数据**；2020–2024 的 美股户/港股户 明细不在接口范围内，存量仍以 CSV 台账为准。
3. 外部资金只有 `Bank Transfer Deposits` +34,676.90（5 笔）与 `Bank Transfer Withdrawals` −7,200.00（2 笔），与台账逐笔一致；**没有任何第三方券商转入**。
4. 成本类流水（费用/融资利息/借券费/股息税）合计 −4,289.22，台账未逐笔记入 —— 这是**明细缺失**，不是「合计少算」：期末现金是券商真实余额，这些钱早已扣在现金里。

`metrics.key_metrics()` 在存在 `data/futu_api/latest.json` 时，会在 `recon_rows` 插入 6 行（流水覆盖 / 现金余额 / 持仓市值 / **持仓明细** / 成本类流水 / 迁移入账），并输出 `recon_api` 供前端 chip 显示；**没有快照文件时这些行不出现**，行为与接入前一致。

**持仓明细行（2026-11-20 新增）**：`_futu_api()` 现在同时汇总券商侧 `positions`（数量为 0 的平仓记录跳过、港股按 fx 折 USD，输出 `positions` / `position_count` / `position_mv_usd`），`_cash_recon()` 输出台账侧 `positions_ledger`，两者由 `_pos_note()` 逐代码比数量并写成一句话（如「券商新增 00700 100 股、GLD 15→10 股」）。**只比数量、不替任何一方改数**；数量差与报价源共同构成市值差。

⚠️ 台账持仓快照（`positions_snapshot`）是账本证据，**拉 API 不会自动改写它**。2026-11-20 用户批准后，改用 `tools/update_from_api.py` 显式覆盖：该脚本把晚于台账最后一条流水的记录补进 `cash_flows`（类型不在白名单就整行跳过并打印，不猜）、用券商在场持仓替换 `futu_main` 的 open 行、券商已无的行置为 `closed/reject` 但保留原字段、并把 `positions_snapshot` 推到快照时间。脚本幂等，`--dry-run` 先核对再写。

同日实测：现金锚点从 11-06 的 USD 28,808.21 / HKD 0 变成 11-20 的 USD 31,415.22 / HKD −34,604.74（与 API `funds` 完全一致），持仓 4 只（GLD 10 / IQ 1500 / SQQQ 25 / 00700 100），现金差与市值差由此前的 −1,805.10 / +866.85 收敛到 +0.47 / +0.58。

⚠️ `mv_broker` 此前只做 `qty × st_price`，**没有按持仓币种折 USD**；港股 00700 的 34,840 HKD 会被当成 34,840 美元放大市值。现在按行 `_usd(v, ccy)` 折算。

**迁移入账口径（2026-11-17 已核实：无差异）**：2024-08-03 的「资产迁移」不是只有 USD 进项——同日还有 `−17,141.59` 与 `−25,080.84 HKD`（余额 −42,222.43 HKD，是随迁移一并过来的**港元负债**），08-12 补记 `+341.28 USD`，2025-10-30 有一次换汇。

因此迁移必须按**全量净额**折算：USD 进项 27,902.71 + HKD 腿 −42,208.44 × 0.12746 ≈ **22,523.29**，与台账 `migration` **逐分一致**。只取 08-03 的 USD 正向行会得到 27,561.43，凭空多出 +5,037 的假差额（2026-11-16 版 `_futu_api()` 就是这个错，已修）。**`net_external` 与富途累计盈亏都不需要改**，它们本来就是按全量口径算的。

⚠️ 这条经验适用于所有「同号内部迁移」：负数余额的币种腿属于负债，必须计入净迁移，否则会把负债当成白送的资产。

### 8.4 每日自动同步（2026-11-21 上线）

一条命令把「拉取 → 入账 → 重算 → 导出 → 脱敏 → 发布 → 推送」串起来，入口是 `tools/daily_sync.py`：

```powershell
# 正式跑（等同计划任务做的事）
& ".\.venv\Scripts\python.exe" -X utf8 "tools\daily_sync.py"
# 只拉取 + 核对有没有新流水，不写库不发版
& ".\.venv\Scripts\python.exe" -X utf8 "tools\daily_sync.py" --dry-run
# 本地更新但不推远端
& ".\.venv\Scripts\python.exe" -X utf8 "tools\daily_sync.py" --no-push
```

| 项目 | 值 |
|---|---|
| 计划任务 | Windows 任务计划程序 `ST Futu Daily Sync`，每天 **07:30 WIB**（美股收盘 04:00 之后，取隔夜成交与最新持仓） |
| 解释器 | `.venv\Scripts\pythonw.exe`（不弹黑窗，输出全靠日志） |
| 日志 | `data/logs/daily_sync_YYYYMMDD_HHMMSS.log`（`*.log` 已在 `.gitignore`，不进库） |
| 状态 | `data/logs/last_status.json`：`ok` / 快照时间 / 现金 / 市值 / 现金差 / 流水行数 / 起止时间 |
| 手动触发 | `Start-ScheduledTask -TaskName "ST Futu Daily Sync"` |
| 改时间 | `Set-ScheduledTask -TaskName "ST Futu Daily Sync" -Trigger (New-ScheduledTaskTrigger -Daily -At "06:00")` |

纪律：**任何一步失败就停，绝不发布半成品**。采集失败（多半是 refresh_token 过期）→ 不动数据不发布；导出不是「失败 0 个」→ 不发布；`redact_audit.py` 不 PASS → 不发布。服务不在跑时脚本会用当前源码自己起一个，再导出 —— 这一步是必需的，旧进程会把旧的 `mv_broker` 算法算进静态快照（2026-11-20 就踩过）。

已知边界：`refresh_token` 默认 14 天过期，到期后当天 07:30 那次会失败并在 `last_status.json` 留 `error=collect_failed`，需要重新走一次浏览器授权（`tools/futu_collect.py --check` 可先验）。机器关机会跳过当天，开机后由「错过就补跑」（`StartWhenAvailable`）补上。

---

### 8.5 告警与状态灯（2026-12-12 上线）

**为什么**：2026-11-24 → 12-12 自动同步连续失败 18 天（先是入账报错，后是授权过期），只写了日志，没人知道。

| 组件 | 作用 |
|---|---|
| `app/notify.py` | 统一告警出口：Windows 系统通知（默认开）+ 可选 Telegram / 邮件 / Webhook；全部写 `data/logs/alerts.jsonl`。配置在仓库外 `secrets/notify.json`（模板 `secrets/notify.example.json`）。测试：`python -X utf8 -m app.notify` |
| `app/syncstatus.py` → `GET /api/sync/status` | 最近一次同步结果、距上次成功多少小时、授权剩余天数、隔离区行数，汇总成「状态灯」 |
| 首页 `#alertStrip` | 数据过期（>36 小时）/ 同步失败 / 授权将到期 / 纪律超限 / 计划外成交，一行一类；静态站按 `snapshot-meta.json` 的生成时间算新鲜度 |

**富途授权计时**：refresh_token 是**绝对 14 天**（11-16 授权 → 11-30 失效，中间每天刷新过也没用）。`futu_auth.py` 写 `refresh_issued_at`，`futu_collect.py` 刷新 access_token 时**不动它**；旧版用 `obtained_at` 计时，每次刷新都被重置，所以永远显示「还剩 13 天」。≤3 天开始每天提醒，采集器遇到失效返回退出码 3，同步告警「token_expired」。

**流水隔离区**：API 里映射不到台账类型、或余额/时间解析失败的行，写进 `cash_flows_pending`（`resolved=0`），其余行照常入账，不再整批停下。处理方式：确认类型后加进 `tools/update_from_api.py` 的 `TYPE_MAP`，下次同步自动补记，再把隔离区那行置 `resolved=1`。

**纪律推送**：每日同步在导出前调 `/api/discipline`，有超限就推；超限项与上次完全相同则只记日志（周一照推一次），避免天天同一条噪音。

**计划 vs 实际**（`app/plans.py`，`GET /api/plans`）：本地页面每次「模拟」或「新增持仓预检」都记进 `plan_log`；每日同步把追踪起点（`meta.plan_tracking_since`）之后的新成交逐笔对上——同代码、成交前 3 天内有计划 = 计划内，否则计划外并推送。

### 8.6 交易归因（`app/attribution.py` → `GET /api/attribution`，分析页第一块）

四块彼此独立，一块失败不影响其他：按方向/品种/持有期/市场/账户拆胜率、赔率、期望值；逐年成本（交易费、融资利息、融券费、卖空股息、税）对照可归因盈亏；外部存取同日改买 SPY/QQQ 的回放；POEMS ID 仓位权重、IDR 汇率敏感度、与 IHSG 的相关/beta。口径边界写在每块的 `note` / `coverage` 里（美股户/港股户 段只有整段净额，不进逐笔归因）。

### 8.7 富途权益含货基与待交收（2026-12-12 修正）

`portfolio.account_summaries()` 的富途权益此前只有「流水现金 + 持仓」，漏了申购进货币基金的钱和 T+N 待交收（12-12 合计约 3.35 万美元），首页权益被压到 1.7 万、纪律检查分母偏小、风险被夸大。现在当 `futu_assets_breakdown` 与持仓快照同一天时，把 `fund_assets + pending_asset` 记为 `other_assets_usd` 计入权益（与 `metrics._cash_recon` 的 `equity_broker` 同一条件）。

### 8.8 数据库不进 Git（2026-12-12）

`data/st.db` 与 `data/futu_api/futu_api_*.json`（每日 ~320 KB 时间戳副本）不再入库；仓库保留 `data/snapshot/*.csv`（可 diff）与 `data/futu_api/latest.json`。快照里 NULL 写作 `\N`，与空串区分。新 clone / 换机器：`python -X utf8 tools/restore_db.py`；核对：`tools/restore_db.py --check`（逐表逐行比对，应为 PASS）。每日同步在提交前自动跑「WAL checkpoint → export_data_pack → manifest_data → verify_data → 不变量测试」，任何一步不过就不提交。

### 8.9 不变量测试（`tests/`）

`python -X utf8 -m unittest discover -s tests -v`，只用标准库、不联网、几秒跑完：快照往返无损、迁移净额 22,523.29、各账户分段之和 = 合计、现金差 = 0、导出站点无身份字面量、子账户标签不碰金额、授权到期不被刷新推迟、计划核对窗口。改 `metrics.py` / `redact.py` / 同步脚本后先跑一遍。

### 8.10 运行环境

`.venv` 曾绑在豆包沙盒运行时（`AppData\Local\Doubao\...\sandbox_runtime`），豆包一升级就坏（11-16 坏过一次）。用 `powershell -ExecutionPolicy Bypass -File tools\rebuild_venv.ps1` 换成 uv 管理的独立 Python 3.13；计划任务路径不变。每日同步发现 8300 服务比 `app/*.py` 旧时会自动重启它。

### 8.11 选股页 · 多空胜率与输赢面（2026-12-12）

算法全部在 `web/odds.js`（纯函数，浏览器与 Node 共用），用单票 1 年日线在**前端**计算，所以静态站也能实时改参数；测试 `node tests/test_odds.js`（`unittest` 会自动调用）。

| 环节 | 做法 |
|---|---|
| 可操作性 `operability()` | 美股：保证金户可做空（富途、POEMS SG），股价 < 5 美元、空头占流通股 > 15%/30% 逐级警告；港股：仅限港交所指定可卖空证券（有条件），市值 < 30 亿港元标红；印尼：现金户不能做空（按钮禁用并写明理由）；A 股：参考市场，两边都只供参考 |
| 止损 / 止盈 | 缺省 2× / 3× 波动尺度；波动尺度 = max(ATR14, 0.8 × 1.25 × 全年日收益 σ)，防止停牌、横盘把 ATR 压成 0；至少隔 3 个最小价位（IDX / 港交所分档） |
| A 历史回放 | 每个交易日按同规则进场，逐日用高 / 低价判先碰哪条线；跳空按开盘价成交，同日双碰算止损 |
| B 去趋势块自助 MC | (开 / 高 / 低 / 收 相对前收) 5 日一块重抽 4,000 条路径，扣平均日收益（不预测方向）；在无漂移随机游走上贴合理论值 P = 止损距离 / 两线距离（测试里校验） |
| 合并 | p = (n_eff·p_A + 12·p_B) / (n_eff + 12)，n_eff ≈ 回放天数 / 持有期 |
| 成本 | 双边佣金 / 印花税 / 交易费；做空加借券费（无券商报价时按空头占比估：常规 0.5%/年，偏紧 5%，极难 15%；港股 3%）与应付股息，按平均实际持有天数计 |
| 判定 | 净期望 > 1 个标准误 → 正期望；< −1 → 负期望；之间不显著。凯利只用止盈 / 止损两种结局的条件胜率 |
| 输赢面 `sizing()` | 仓位 = min(单笔风险反推, 单票 30% 集中度, 现金户可用现金)，按每手取整（印尼 100 股；港股每手因股而异，提示按券商取整），给出止盈 / 止损 / 到期 / 期望四种金额 |
| 记为计划 | `POST /api/plans/log`（source=`odds`，`note` 记参数与胜率），每日同步据此判断成交是否计划内 |

停牌提示：末尾连续 ≥5 天开高低收完全相同且等于前收，即警告「疑似停牌或数据源未更新」（2026-12-12 PTPP 已连续 50 天不动）。

### 8.12 停牌状态（2026-12-23，`app/suspension.py`）

- 表 `suspensions`：`source=manual`（有公告依据，`POST /api/suspensions` 标记 / `active=false` 解除）或 `auto`（每日同步 `POST /api/suspensions/scan`：在场持仓末尾连续 ≥10 个交易日开高低收不动；价格恢复跳动只自动解除 auto）。
- 停牌持仓仍按最后价记账（`equity_usd` 不变），另给 `suspended_usd` / `liquid_equity_usd`；`overview.suspended.scenarios` 给出按最后价 0% / 50% / 100% 复牌的总权益。
- 纪律检查（`review()` 与预检 `check()`）的分母改用**可交易权益**，敞口剔除停牌行；新增 `suspended` 提示项（status=info，不触发告警）；对停牌代码预检直接 danger。
- 选股页：停牌代码两个方向都不可下单（数字仅参考）。PTPP 已于 12-23 手动标记：BEI 2026-10-05 起暂停交易（推迟付息，Peng-SPT-00019/BEI.PP3/10-2026）。

### 8.13 富途逐笔成交 → FIFO（2026-12-23，`app/fifo.py`）

- `futu_collect.py` 新增 `fills_history`（每市场 90 天一窗、每页 50 条，失败只记 `fill_errors`，不影响流水/持仓）。
- `update_from_api.py` 在持仓更新后：`fifo.ingest()` 写 `futu_fills`（按 deal_id 去重）→ `fifo.build()` 全量重建 `trade_events`（source=`futu:fills`，带 `holding_days`）。
- 只产出分界日（ST 台账事件最后一天，2026-09-17）之后的平仓；期初批次 = 券商现持仓 − 成交净额（成本未知 → 与之配对的平仓记 reject，不编造成本），覆盖到 2024-08-05 时预置迁移随迁的 01519 / AVGO；构造上期末余量与券商持仓一致，`meta.fifo_check.position_diffs` 不为空说明有成交缺失。
- 盈亏为毛盈亏（费用在交易归因「成本侵蚀」单独算，与 ST 台账事件口径一致）。

### 8.14 自动复盘（2026-12-23，`app/reviews.py` + `app/odds.py`）

- `app/odds.py` 是 `web/odds.js` 的逐行移植（mulberry32、浮点顺序一致），`TestOddsParity` 用 node 校验两边逐位相同。
- 每日同步 `POST /api/reviews/run`：对 2026-09-18 之后、尚未复盘的成交逐笔推断动作（开/加/减/平/反手），开仓与加仓用**成交日之前**一年日线跑胜率引擎记下判定；减仓与平仓记 FIFO 已实现与持有天数；标记 负期望下单 / 空头加仓 / 杠杆ETF / 杠杆ETF隔夜（持有 ≥0.3 天）/ 计划外（仅开仓类）。`GET /api/reviews` 给最近 40 笔与 7 / 30 天汇总，分析页「交易复盘」展示。
- 「计划外成交」不再单独推送，改进每周汇总。

### 8.15 告警策略（2026-12-23，`app/alertpolicy.py`）

- 每条纪律规则带 `value / limit_value / hard_value`（赔率、期望为 `lower_is_worse`），跨天保存「生效级别」于 `last_status.json.discipline_state`。
- 升级须越过阈值再多 10%（期望值用 5 USD 绝对缓冲），降级须回到阈值以内再多 10%；缓冲带内波动级别不变。只有**升级**即时推送；好转与持续超限进**每周汇总**（周一第一次成功同步，或距上次 ≥7 天），汇总还含复盘、停牌、授权剩余天数。上线后第一次运行只建基线不推送。
- 推送失败等 60 秒重试一次再告警；服务日志在服务重启时按 2 MB 滚动（留 3 份）；富途时间戳快照留 30 天 + 每月第一份，同步日志留 60 天；有人工价的代码不再请求 Yahoo，查不到的代码 6 小时负缓存，yfinance 自身的报错输出已静音。

---

## 9. 本地开发流程

```powershell
# 起服务（工作目录必须是仓库根）
uv run --with fastapi --with uvicorn --with yfinance python server.py
# 端口默认 8300；日志重定向到 server.out.log / server.err.log
```

- **改代码必须先杀掉 8300 的监听进程再启动**，否则跑的还是旧代码：
  `Get-NetTCPConnection -LocalPort 8300 -State Listen | Select -Expand OwningProcess -Unique | Stop-Process -Force`
- 前端改完要 bump 版本号（`web/index.html` 里 `style.css?v=` / `app.js?v=`），否则浏览器用旧缓存。
- 12–16 秒后接口才可用（首次要拉汇率/行情）。
- **本机 venv 绑定的是运行时自带的 Python 基础路径**。基础路径一变（平台升级/换机），`.venv\Scripts\python.exe` 会报 `did not find executable at …`；修复方式：`Rename-Item .venv .venv.broken` → `python -m venv .venv` → `pip install -r requirements.txt`。2026-11-16 已重建一次。

**跑任何导入 `app.*` 的 Python 脚本，必须带 `--with yfinance --with fastapi`**，否则 `app.market` 导入时 `ModuleNotFoundError: No module named 'yfinance'`。

---

## 10. 改完必须走的验收清单

1. `GET /api/health` 200；`GET /api/health/verify` 差异项=0 或已解释。
2. 改动涉及的接口用 `Invoke-RestMethod` 直连 8300 看真实 JSON（`fastapi.testclient` 因缺 httpx 不能用）。
3. 界面（本地 `?v=<新值>`）逐块对照数字；有 warn 的地方要能说清是什么差异。
4. 重启 → `uv run ... tools\export_static.py` → **失败数必须为 0**。
5. `git push main` → gh-pages 推送 → 线上 `?v=` 打开验收。
6. 数据有变化时收尾四件套：

```powershell
python -c "import sqlite3;c=sqlite3.connect(r'data\st.db');print(c.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone());c.close()"
python tools\export_data_pack.py   # 表快照 CSV
python tools\manifest_data.py      # data/ 全量 sha256 清单
python tools\verify_data.py        # 必须 PASS，否则仓库里的数据与清单不符
```

`st.db` 是 WAL 模式：**不 checkpoint 就提交，最新写入还在 `-wal` 文件里，仓库里的库是旧的**。

---

## 11. 已知坑（踩过，别再踩）

| 现象 | 原因 / 处理 |
|---|---|
| 静态站数据看起来是旧的 | 浏览器缓存了上一次部署的 `data/index.json`（shim 版本号没变时）；用 `?v=` 换 URL，或确认 `static-shim.js?v=` 已随新部署变化 |
| 线上页面切 tab 数据不刷新 | hash 导航不触发重新加载；用 `bu.js` 点击 `.tabs button` 或加 `?v=` |
| `usd(...)` 在 `web/app.js` 里报未定义 | 没有 `usd()` 这个函数，用 `money()` / `money2()` / `signed()` / `pct()` |
| `PHILLIPMMF.SG` 报价 404 | Yahoo 无此代码，走 `price_overrides` 人工价 |
| `/api/hygiene` 没有 `rows` | 它返回 `summary` + `flagged`，明细在 `flagged` 里 |
| `fastapi.testclient` 报 `ModuleNotFoundError: httpx` | 本机没装 httpx2；用 `Invoke-RestMethod` 直连服务 |
| 前台 PowerShell 15 秒被转后台 | 长命令（导出、浏览器验收）用 `run_in_background` 或 `TaskOutput(block=true)` |
| `docs/data` 里出现两份同名接口快照 | 旧哈希没被清理；`export_static.py` 会清，若仍出现说明导出中断，重跑一次 |
| POEMS SG 的 realized 被当成 2026 年业绩 | 那是 2020–2022 台账口径；指标卡 `return_basis` 已写明，别再合并两段 |

---

## 11.4 亏损差额拆解（`gap_bridge`）

分析页「亏损差额拆解 · 账簿 → 记忆参照」表格由 `key_metrics()` 的 `gap_bridge` 驱动。**「记忆 −5 万」是概念参照，不是凭证**，所以这一段的纪律是：

1. **只有能查证的项才进合计**。当前合计 = 三账户券商资金口径合计（富途 + SG + ID），逐段都能落到成交/流水/单据。
2. **记忆 −5 万单列为参照行**，`kind="ref"`，不进入任何加法；它与账簿的差单列成 `kind="gap"`（无凭证支持），明确写「没有成交、流水、单据能证明，故不入账」。
3. **在手持仓浮亏只作说明**（`kind="warn"`，不并入合计）。资金口径把在手持仓按零资产处理，再把 `unrealized_pl` 加回去就是混两种口径，会让合计凭空变负。
4. **成本类流水（费用/融资利息/借券费/股息税）不是「漏算亏损」**。期末现金是券商真实余额，这些钱早已扣在现金里；台账只是没逐笔记明细。核对表那条已按「明细缺失」表述，不再写成差额来源。
5. **AMAT 394 股行 `v=null`**，前端显示「—」：原值 46,843.49 已按「转出本账本」移出，转出价与结果无凭证，只标注不折算。

口径要点：`total_pnl = 期末现金 + 持仓 − net_external`，其中 `net_external = deposit + withdraw + migration`，因此**所有已发生费用/利息/税都自动体现在现金里**，加总不会少算，只是明细不可见。

---

## 12. 从零 clone 起跑

```powershell
# 要跑系统（含真实数据）：clone 私有库
git clone https://github.com/PLJKT/ST-archive.git ST
cd ST
uv run --with fastapi --with uvicorn --with yfinance python server.py

# 只读代码 / 看站点：clone 公开库（无 data/，起服务会空库）
git clone https://github.com/PLJKT/ST.git
```

私有库自带全部原始单据与表快照；clone 后先跑 `python -X utf8 tools\restore_db.py` 重建 `data/st.db`（数据库本身不再入库，见 8.8），然后就能直接跑，不需要回券商门户或邮箱取证；跑前用 `python tools\verify_data.py` 确认 `data/` 与 `manifest.json` 一致（应为 `PASS`）。要重建库见 `data/README.md`「重建」一节。

公开库只有代码和 `docs/`，clone 后 `data/` 里只有 `universe.csv`，直接起服务会得到空库 —— 这是设计，不是 bug。

---

## 13. 待办（诚实清单）

- **2026-12-12 已处理**：授权计时修正 + 到期提醒；同步失败/纪律超限/计划外成交推送；流水隔离区；首页状态灯；交易归因；富途权益补货基与待交收；PGAS 持仓行改为 closed；st.db 出库 + 快照重建工具；NUMBERS.md 自动生成；子账户尾号在站点上改为「美股户/港股户/综合户」；不变量测试；venv 重建脚本（需在本机运行一次 `tools\rebuild_venv.ps1`）。
- **需要你从券商/邮箱补的数据（代码无法代劳）**：① 美股户 成交按年分段重新导出（现有 4,200 行疑似上限截断）；② 港股户 港股户资金明细（出入金）；③ POEMS ID 的 PGAS 卖出成交确认（已补：10-22 卖 17,500@1,380、10-27 买回 10,000@1,255、10-28 卖 10,000@1,275，三份都在 `data/raw/poems_txt`）；④ POEMS SG 2025-12→2026-09 月结单。放进 `data/source/` 对应目录后重跑导入即可。

- **POEMS SG 中间流水**：只覆盖 2025-11 与 2026-10，2025-12 → 2026-09 缺 10 个月；补齐后才能重建 SG 2026 年成交与替代 realized 口径。
- **富途持仓已按 11-09 快照校正，但缺中间流水**：只有券商最终数量与成本，没有 2026-09-24 → 11-09 的逐笔成交明细，重建分账户 FIFO 仍需成交/订单 CSV 的新导出。FIFO −15,917.8 与券商现金口径 −21,188.6 的 5,270.8 差额仍未拍板。
- **POEMS ID 现金缺 PGAS 回款**：10,000 股 PGAS 已清仓（11-09 快照为 0），但成交发生在 11-06 之后、62 份单据里没有这笔，现金 35,342,054.57 IDR 未含卖出回款（约 14.9M IDR），ID 权益暂被低估约 820 美元。
- **"累计亏 5 万"已口径澄清**：分账户合计 −27,262.5（2020-02→2026-11-11，券商资金口径），与"净投入 vs 已退出+现值（综合户 起）"完全闭合（差 0.00）。旧仪表的 49,293.65 是「富途 9-24 净投入 42,952.97 + SG 旧户本金 23,110」对「富途单户权益 16,769.32」的混合口径，既漏了 SG 新户与 ID 的本金和权益，也不是终身数字。旧结论"迁移被重复计成本金"已撤销——账户之间没有互转；富途 08-03 那次迁移是同号内部子账户升级。这段差额若要再缩，只剩 2019 及以前是否还有别的券商账户。
- **港股户（港股）仍缺出入金**：美股户 已于 2026-11-11 补齐 24 笔，但导出只覆盖美股子账户；港股户 没有同类文件，合并段盈亏仍是「净现金流 − 费用 + 结转持仓计值」推导值（warn）。另有两个未定案：资金明细的「余额」不像纯现金、2021-04→2022-04 的成交疑似不在导出内（4,200 行像上限截断），需按年分段重导才能确认。
- **AMAT 394 股已定案为「转出」**：2023-03-03 之后无成交、迁移只有现金没有证券转入、综合户 侧 0 次出现 → 证券转仓本来就不写现金流水。按原值 46,843.49 移出本账本，不计亏损也不计资产；2022-2024 段维持 −3,265.9，全历史 −27,262.5。若日后在别处找到，另立持仓，不回填。
- **收盘价定时任务未创建**：`tools/update_close.py` 就绪，`schtasks` 还没注册；人工价只落本地库，不进静态快照。
- **静态快照不含 `/api/prices/*`**：线上看到的价源标签是最新一次导出时的状态。
- **隐私已分层，但历史不可回收**：旧公开周期（2026-11-09 之前）的仓库已被 fork/缓存可能留存，git 历史无法改写；现在公开面（`PLJKT/ST` 代码 + 站点）已 0 命中身份信息，见 §8.1。
