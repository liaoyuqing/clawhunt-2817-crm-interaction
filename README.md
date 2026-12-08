# clawhunt-2817-crm-interaction

工单 **2817 /【S2-CRM-020】** 的可运行实现：会员空间平台中「互动记录」的**发生时间口径**、**纪要清洗**、**关联对象一致性**与**编辑窗口**四组规则，同时给出批量写入的原子性与逐条报错下标。

- 技术栈：Python 3.11+、FastAPI、SQLAlchemy 2、Pydantic 2、PostgreSQL 16（测试可跑内存 SQLite）
- 规则全部收在纯函数库 `crm/validation/interaction.py`，服务层只做挂接，便于单测与复用
- 每条验收都有真实 HTTP 请求产出的证据：`docs/checks/ac-states.log` 与 `docs/checks/ac-evidence.log`
- 一键复跑：`python tools/run_checks.py`（见下）

## 目录结构

```
crm/
  app.py                  FastAPI 应用、路由、统一错误信封、会话依赖
  service.py              写入编排：create / create_bulk / update / get
  validation/interaction.py  规则唯一实现（时间、清洗、类型、下一步、关联、编辑窗口）
  repository.py           关联对象存在性与企业归属查询（按 org 隔离，忽略软删）
  models.py               表结构：公司/联系人/商机/线索/互动记录
  schemas.py              请求与响应模型（extra=forbid）
  errors.py               错误码与 CrmError
  config.py               环境变量配置（默认时区、编辑天数、时间余量）
  timeutil.py             UTC 归一化、按年平移、Clock / FrozenClock
  dbtypes.py              强制 aware-UTC 的 TypeDecorator
  iam.py                  请求头身份与权限解析
tests/                    参数化单测 + 接口测试（含负向用例）
tools/
  run_checks.py           复跑并生成 docs/checks/*.log（唯一入口）
  ac_evidence.py          逐 AC 证据表（真实 HTTP 调用）
  negctl.py               变异自检：改坏规则，要求证据变红
docs/checks/              真实运行日志（提交在仓库里）
```

## 一键复跑

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
python tools/run_checks.py
```

`tools/run_checks.py` 依次执行：环境版本 → SQLite 全量测试 → 逐 AC 证据 → 变异自检 →（可选）PostgreSQL 16 测试，全部输出写入 `docs/checks/`，结束时打印 `RUN_CHECKS: PASS` 并以 0 退出。

单独跑某一项：

```bash
python -m pytest -q                      # 全量接口与规则测试
python tools/ac_evidence.py              # 逐 AC 证据（44 行 PASS）
python tools/negctl.py                   # 4 个变异，全部必须被检出
python -m pytest -q -s                   # 设了 CRM_TEST_PG_URL 时连库一起验
```

PostgreSQL 16 验证需要连接串，只从环境变量读取，不写进任何文件：

```bash
# bash
export CRM_TEST_PG_URL='postgresql+psycopg://<user>:<password>@<host>:5432/<database>'
# PowerShell
$env:CRM_TEST_PG_URL='postgresql+psycopg://<user>:<password>@<host>:5432/<database>'
```

未设置该变量时，两条 PostgreSQL 用例自动 skip，其余用例照常运行。

起服务：

```bash
export CRM_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:5432/<database>'
python -m crm            # 默认端口 8080，可用 CRM_PORT / CRM_HOST 覆盖
```

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/crm/interactions` | 单条写入，成功 201 |
| POST | `/api/v1/crm/interactions/bulk` | 批量写入（1–200 条），全部成功才落库，成功 201 |
| PATCH | `/api/v1/crm/interactions/{id}` | 局部更新，只能改传了的字段 |
| GET | `/api/v1/crm/interactions/{id}` | 读取，跨组织或已删返回 404 |
| GET | `/api/v1/crm/interactions/meta/rules` | 当前生效的规则常量，便于前端展示 |
| GET | `/healthz` | 存活探针 |

身份从请求头读取：`X-Agent-Id`、`X-Org-Id`（必填，缺失 401）、`X-Site-Id`、`X-Permissions`（逗号分隔，含 `crm.interaction.manage` 时可越过编辑窗口）。生产环境应由网关注入这些头，本仓库不实现登录。

错误统一返回：

```json
{"error": {"code": "CRM_OCCURRED_AT_OUT_OF_RANGE", "message": "...", "details": {"lower_bound": "...", "upper_bound": "..."}}}
```

## 规则表

### 1. 发生时间 occurred_at（AC1）

| 项 | 规则 |
| --- | --- |
| 不带时区的时间 | 按 `CRM_DEFAULT_TZ`（默认 `Asia/Shanghai`）解释，再换算成 UTC 存库 |
| 带偏移的时间 | 按偏移换算成 UTC，不做二次解释 |
| 上界 | 不得晚于服务器 now + `5` 分钟，**恰好 +5:00 通过，+5:00.001 拒绝** |
| 下界 | 不得早于 now 往前 3 个日历年，**恰好 3 年前通过，早 1 秒拒绝**（2 月 29 日回退到 2 月 28 日） |
| 越界 | 422 `CRM_OCCURRED_AT_OUT_OF_RANGE`，details 带 `lower_bound` / `upper_bound` / `occurred_at` |
| 存储 | PostgreSQL `timestamptz`；SQLite 存 UTC 墙上时间，由 TypeDecorator 补 tzinfo |

证据：`docs/checks/ac-evidence.log` 中 `AC1` 的 8 行，含 naive `2026-12-08T20:00:00` → `2026-12-08T12:00:00Z`，以及直查数据库得到的墙上时间 `2026-12-08 12:00:00`。

### 2. 纪要清洗（AC2）

| 项 | 规则 |
| --- | --- |
| 空白 | 去首尾空白（含全角空格、`\r\n`、制表符） |
| 控制字符 | 删除 C0/C1 控制字符（保留 `\n` 用于分段） |
| 空行 | 连续 3 个及以上换行压成 2 个换行（即最多保留 1 个空行） |
| 身份证 | 18 位（末位可为 `X`/`x`）且出生日期、地区码合法 → 替换为 `[已隐藏]` |
| 银行卡 | 16–19 位连续数字 → 替换为 `[已隐藏]` |
| 计数 | `masked_count` = 实际替换次数，同一号码出现两次记 2 |
| 长度 | 清洗后 1–5000 字符；空或超长 → 422 `CRM_SUMMARY_INVALID`，details.reason 为 `empty` / `too_long` |

证据：`AC2` 的 6 行，包括 `[已隐藏]` 原文、`masked_count=2`、同号两次记 2、无号码记 0，以及「18 位号码末位为 X」这个只能被身份证规则命中的隔离用例。

### 3. 类型与时长（AC3）

| 类型 | duration_minutes |
| --- | --- |
| `call`、`meeting` | 必填且 ≥1，缺失 422 `CRM_DURATION_REQUIRED` |
| `email` | 禁止出现（含 0），出现 422 `CRM_DURATION_NOT_ALLOWED` |
| `visit`、`event`、`wechat`、`other` | 可选，给了就必须 ≥1，0 或负数 422 `CRM_DURATION_INVALID` |
| 其它取值 | 422 `CRM_INTERACTION_TYPE_INVALID`（大小写敏感，`Call` 也算非法） |

### 4. 下一步 next_action / next_action_due

| 项 | 规则 |
| --- | --- |
| 有 due 必须有 action | 否则 422 `CRM_NEXT_ACTION_REQUIRED` |
| due 窗口 | 从 occurred_at 在 `CRM_DEFAULT_TZ` 下的当天起算，到今天 + 180 天（含端点）；越界 422 `CRM_NEXT_ACTION_OUT_OF_RANGE` |
| 只有 action | 允许，落库时去掉首尾空白 |
| 日界 | 判断用业务时区的日历日，`23:59` 与次日 `00:01` 结果不同 |

### 5. 关联对象一致性

| 项 | 规则 |
| --- | --- |
| company_id | 必须是本组织内未删除的公司，否则 422 `CRM_RELATION_NOT_FOUND` |
| contact_id / opportunity_id | 所属企业必须等于 company_id，否则 422 `CRM_RELATION_MISMATCH`（details.field 指明字段） |
| lead_id | 未关联企业可挂；已关联其他企业则 422 `CRM_RELATION_MISMATCH` |
| 隔离 | 跨组织的对象等同不存在（不泄露存在性） |

### 6. 编辑窗口（AC4）

| 项 | 规则 |
| --- | --- |
| 窗口 | `created_at + CRM_INTERACTION_EDIT_DAYS`（默认 7 天），**恰好第 7 天可改，+1 秒拒绝** |
| 超时 | 409 `CRM_INTERACTION_LOCKED`，details 带 `locked_after`、`edit_days` |
| 豁免 | 持有 `crm.interaction.manage` 时可改，其它权限不行 |
| 系统纪要 | `source=system` 的记录，summary 永远不可改（409 `CRM_SUMMARY_IMMUTABLE`），即使有 manage；其它字段仍可改 |
| 判定顺序 | 先判系统纪要，再判窗口 |

### 规则执行顺序

`prepare_write` 固定顺序：时间 → 纪要（清洗+长度）→ 类型 → 时长 → 下一步 → 关联。首个失败即返回，所以同一请求带多个错误时，错误码可预期；批量写入会把失败条目的下标写进 `details.index`，且整批不落库。

## 错误码

| code | HTTP | 触发 |
| --- | --- | --- |
| `CRM_UNAUTHENTICATED` | 401 | 缺 `X-Org-Id` |
| `CRM_REQUEST_INVALID` | 422 | 请求体结构错误（多余字段、类型不对、items 越界） |
| `CRM_OCCURRED_AT_OUT_OF_RANGE` | 422 | 时间越界或无法解析 |
| `CRM_SUMMARY_INVALID` | 422 | 清洗后为空或超长 |
| `CRM_INTERACTION_TYPE_INVALID` | 422 | 类型不在 7 个枚举内 |
| `CRM_DURATION_REQUIRED` | 422 | call/meeting 缺时长 |
| `CRM_DURATION_NOT_ALLOWED` | 422 | email 带时长 |
| `CRM_DURATION_INVALID` | 422 | 时长 <1 |
| `CRM_NEXT_ACTION_REQUIRED` | 422 | 有 due 无 action |
| `CRM_NEXT_ACTION_OUT_OF_RANGE` | 422 | due 不在 occurred_at 当天至 +180 天 |
| `CRM_RELATION_NOT_FOUND` | 422 | 关联对象不存在或跨组织 |
| `CRM_RELATION_MISMATCH` | 422 | 关联对象企业不一致 |
| `CRM_INTERACTION_LOCKED` | 409 | 超过编辑窗口且无 manage |
| `CRM_SUMMARY_IMMUTABLE` | 409 | 改系统记录的 summary |
| `CRM_INTERACTION_NOT_FOUND` | 404 | 记录不存在、已删或跨组织 |

## 验收对照

| AC | 实现 | 测试 | 证据命令 |
| --- | --- | --- | --- |
| AC1 时间口径 | `validation/interaction.py` 的 `normalize_occurred_at` | `test_validation_unit.py::test_occurred_at_*`、`test_api_single.py::test_ac1_*` | `python tools/ac_evidence.py --only AC1` |
| AC2 纪要清洗 | `clean_summary`、`validate_summary_length` | `test_validation_unit.py::test_clean_summary`、`test_ac2_*` | `python tools/ac_evidence.py --only AC2` |
| AC3 类型与时长 | `validate_type`、`validate_duration` | `test_validation_unit.py::test_duration_rules`、`test_ac3_*` | `python tools/ac_evidence.py --only AC3` |
| AC4 编辑窗口 | `assert_editable`、`edit_deadline` | `test_validation_unit.py::test_edit_window`、`test_api_update.py` | `python tools/ac_evidence.py --only AC4` |

## 设计说明

- **时间口径**：库里只存 UTC，展示层再按业务时区渲染。naive 输入按 `CRM_DEFAULT_TZ` 解释是为了兼容前端直接把 `datetime-local` 值丢过来的情况；带偏移的输入按偏移走，避免二次换算。上界用服务器 now 而不是客户端时间，5 分钟余量覆盖请求排队与时钟漂移。
- **为什么用 > 而不是 >=**：窗口判定 `now > created_at + 7d` 恰好让「第 7 天整」通过、「第 7 天 + 1 秒」拒绝，与需求里的天数语义一致；时间上界同理（`moment > now + 5min`）。
- **掩码顺序**：先身份证后银行卡。18 位身份证同时满足 16–19 位数字，两条规则都会命中，最终仍只留一个 `[已隐藏]`；先跑更严格的身份证规则，才能保证末位 `X` 的号码也被处理。
- **保守掩码**：任何 16–19 位连续数字都会被当成银行卡掩码（例如订单号），这是需求「无差别掩码」的直接后果；如果业务上需要豁免，应在需求层给出白名单，而不是放宽正则。
- **批量原子性**：先在内存里逐条 prepare，全部通过才开写事务；任何一条失败返回 `details.index`，整批回滚。
- **权限简化**：本仓库用请求头模拟网关鉴权，只实现 `crm.interaction.manage` 一个权限位；接入真实 IAM 时替换 `crm/iam.py` 即可，规则层不感知。
- **规则单一来源**：校验全部在纯函数里，API 与批量、更新共用同一套函数，避免「单条能过、批量不过」的口径分叉。

## 已知缺口 / 非目标

- 不实现登录、刷新令牌、组织切换；身份完全信任网关注入的请求头。
- 不实现软删接口、审计日志检索、附件与 @提醒；表结构预留了 `deleted_at` 与审计字段。
- 掩码只覆盖身份证与银行卡两类，手机号、邮箱按需求未做处理。
- 数据库迁移未引入 Alembic，建表靠 `create_all`，适合演示与测试库；生产需要迁移脚本。
- SQLite 下 `timestamptz` 语义由 TypeDecorator 模拟，真正的时区类型只在 `tests/test_pg16.py` 里验证。

## 安全

- 仓库内没有任何密钥、令牌、连接串或主机地址；数据库连接串只从 `CRM_DATABASE_URL` / `CRM_TEST_PG_URL` 读取。
- `tools/run_checks.py` 写日志前会脱敏连接串、回环地址、IP 与 40 位散列。
- 错误信息不回显请求体原文，纪要内容不会出现在日志里。
