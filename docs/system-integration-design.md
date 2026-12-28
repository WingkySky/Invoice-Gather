# 灵工业务作业系统（LHYG Ops）总体设计

> 范围：把 Invoice-Gather / TaxCalculatorWeb / lhyg-tool / payment-build / template-converter 五个工具，结合《灵工商社资料汇总.xlsx》《总体代办事项一览20261104正式版.xlsx》两份日常台账，整合为一条端到端业务流水线。
> 定位：架构方案（不含代码实现）。结论先行，取舍与风险显式列出，落地按阶段拆分。

---

## 0. 结论摘要

1. **五个工具不是五个产品，是同一条业务链上的五道工序**：明细清洗 → 平台模版 → 算费入库 → 单据出账 → 发票归集对账。当前它们各自完整、彼此不认识，靠人手在 Excel 之间搬运；两份 Excel 就是这条链的"人工总线"。
2. **系统不该重写，应该"定总线 + 收口数据"**：以 `lhyg-tool`（NestJS + Prisma + React，已有 monorepo 与 core 分包先例）作为系统骨架，把 `template-converter` 的解析/映射/模版能力抽成包复用，把 `payment-build` 的单据生成逻辑服务化重写，把 `Invoice-Gather` 保留为独立 Python 服务做发票侧车，把 `TaxCalculatorWeb` 的计税引擎抽成纯函数复用。**不建议**把 Python 与零构建站点一起迁进 TS 工程。
3. **真正的缺口不是功能，是"业务主键"**：现在"商社（客户企业）/平台/我方主体/批次/发票"没有统一 ID，导致 2816 行台账里同一个平台出现 32 种写法（实为不同费率阶段）、`发票类目` 表头重名两次、对账差异记在自由文本备注里（882 种写法）。方案第一优先级是**主数据 + 批次（Batch）这个业务主键**，其余能力都挂在它上面。
4. **两条数据边界必须钉死**：公司业务库（SQL Server 2008 R2）除官方存储过程 `UpdateLHYGData_new` 外只读；系统自己的台账/发票/对账数据放**独立应用库**，与公司库物理隔离。
5. **落地分 6 阶段，前两阶段不写业务功能只做数据底座**（主数据 → 台账化），第三阶段起才有"新功能"；每阶段都能独立交付并回退。

---

## 1. 现状盘点：五个工具各自的输入 / 输出 / 边界

| 工具 | 技术形态 | 输入 | 输出 | 在业务链上的位置 | 成熟度 |
|---|---|---|---|---|---|
| **template-converter** | Vite 6 + TS 5.7，纯前端；`dist-single` 可双击运行 | CSV / Excel / PDF（文字版）/ 图片 OCR；知识库（商社、平台、税源地、任务、批次） | 移步到岗 / 身边云 / 本公司 / 奥塞斯 / 自定义 五种平台发放模版（xlsx/csv，可拆分打包） | **工序 A**：业务明细 → 平台可导入的发放表 | 高（562 单测 + 224 产物基线比对） |
| **lhyg-tool** | NestJS 10 + Prisma + React 18 + AntD 5，npm workspaces（`src/core`、`server`、`web`） | 平台发放 Excel（16 列）+ 年月 | 模板下载；逐行校验结果；写 `临时表+操作员` → `EXEC UpdateLHYGData_new` → 逐行错误反馈 | **工序 C**：发放数据 → 公司业务库入机（算费由存储过程执行） | 高（含红线：导入不自动化测试） |
| **TaxCalculatorWeb** | 零构建原生 JS（23 模块 = 线上产物） | 收入/工资参数；批量表格（姓名、身份证、金额、城市、年终奖、专项附加） | 个税结果、单位成本、公式版 xlsx、打印 PDF、分享链接 | **工序 B**：个税测算与复核 | 高（337 城政策库，逐城可溯源） |
| **payment-build** | 单 HTML（2161 行，CDN 加载 exceljs/jszip） | 3 份 Excel：结算明细 / 商社任务描述 / 附件 8 样式参考 | 按商社/月份拆分的《服务结算单》《成果验收单》 | **工序 D**：结算出账单据 | 中（无构建、无测试、无版本基线） |
| **Invoice-Gather** | Python 3.14 + SQLite + 标准库 HTTP（8000 端口） | 多邮箱（IMAP / 腾讯企业邮 API）、本地 PDF | 发票库（买家/卖家/金额/发票号/日期/城市）；按模板回填发票号；PDF 打包 + 清单；JSON API（`--json`） | **工序 E**：发票归集与回填 | 高（注意：其 `reconcile` 是"PDF 文件与发票表对齐"，**不是**财务对账） |

### 1.1 关键观察

- **能力重叠**：`template-converter` 的商社知识库（`KB_MAIN_HEADERS`）与《灵工商社资料汇总》同构（商社编号/简称/全称/纳税人识别号/签约费率/签约主体/任务名称/服务内容）；它的"配置表"（平台、税源地、签约主体映射、平台→税源地映射）又与 lhyg-tool 的 `wfzlb`/`cspz` 实时主数据同构。**同一个主数据被三处各存一份**：Excel、浏览器 localStorage、只读业务库。
- **能力断层**：没有任何一个工具知道"批次（某商社某月某平台的一次结算）"这个对象。批量发放在 template-converter 里是一次性导出、在 lhyg-tool 里是一次性导入、在 payment-build 里是一次性生成、在 Invoice-Gather 里是一次性匹配——**四段流水线之间没有可追溯的句柄**。
- **台账即数据库**：《总体代办事项一览》的 `发放` sheet 是一张 2816 行 × 25 列的事实表，已经承担了"结算 + 开票 + 入机 + 发放 + 对账"五件事，且列结构已漂移（`发票类目` 出现两次、`开票申请`/`发票号码` 只填了 2~3 行、`需实发`/`付款金额`/`是否处理` 三列近乎空置）。这是"该上系统了"的最强信号。

---

## 2. 业务真相：两份 Excel 说明了什么

### 2.1 实体与数量（实测）

| 实体 | 来源 sheet | 规模 | 说明 |
|---|---|---|---|
| 商社 = 客户企业（**同一实体**） | 灵工商社资料汇总·Sheet1（405 行，编号唯一）+ 总体代办·信息一览表（298 行） | **合并为一条主数据**，两表按编号/名称对齐 | 灵工表偏合同侧（13 列：费率、签约主体、任务、合同期）；一览表偏客户侧（16 列：行业、地区、渠道、现用平台、平台费率、发票类型）。`任务名称/服务内容` 空 220 行、`合同起止` 空 273 行 |
| 我方服务主体 | 总体代办·公司信息查询 | **14 行**（含分公司） | 纳税人识别号、地址、电话、开户行、账号、发票类型、社保人数 |
| 我方财务分工 | 总体代办·财务分工 | **25 行** | 主体 → 会计/岗位 → 负责事项（决定单据与发票的接收人） |
| 发放事实（明细行级） | 总体代办·发放 | **2816 行 × 25 列** | 370 个发放日、197 个商社简称、6 个收款单位、32 种平台写法、7 个渠道、15 个部门 |
| 交付物审批 | 总体代办·成果及合同审批 | **12 行** | 日期/发起时间/商社/需发起审批企业/成果内容/审批发起/盖章/发出 |

> 注意：**商社就是客户企业，不做两套主数据**。两张表是同一批客户的两个视图（合同视图 405 行 / 客户视图 298 行），差集是"待补录"清单而不是两类实体。统一落 `merchant` 一张表、以 `ssbh` 为主键，字段级用 `source`/`updated_at` 标记取自哪张表。备注里"博跃-安徽邦临、邦信"这类写法是同一客户的不同合同记录，不再引入 `company` 实体。

### 2.2 发放表字段语义（列 → 业务含义）

| 原列 | 语义 | 归属域 |
|---|---|---|
| 发放日期 / 所属部门 / 商社 / 渠道 | 批次维度（何时、哪个部门、哪个商社、哪条渠道） | 结算 |
| 收款单位 | **我方开票/收款主体**（友谊对外/友谊人力/南沙友谊/佛山友谊/国合咨询/外服人才） | 主数据 |
| 收款金额 | 客户付给我方的金额（含服务费） | 应收 |
| 税前金额 / 支出金额 | 个人税前合计 / 我方付给平台的金额 | 应付 |
| 平台 | 服务商；名称后缀带费率标注（如"身边云（腾石）5.7%"），是**同一平台的不同费率阶段** | 主数据 |
| 开票给客户 / 发票号 / 发票类目（第 1 个） | **销项**：我方 → 客户 | 发票 |
| 平台申请开票 / 平台开票号 / 发票类目（第 2 个） | **进项**：平台 → 我方 | 发票 |
| 入机 / 发放情况 | 是否已进公司系统 / 是否已发给个人 | 状态 |
| 注意事项 / 发票对账备注 | 差异与例外（"多申请1分""可能要红冲"） | 对账例外 |

### 2.3 数据质量问题（直接决定方案取舍）

1. 平台 32 种写法混的是"同一平台 + 不同阶段费率/结算主体标注"（如"身边云（华新）""身边云（腾石）5.7%"）→ 归一为 `platform` 一条主数据，费率按**阶段/版本**记入 `platform_rate`（带生效区间），不为每种写法建实体。
2. `发票类目` 表头重名两次、语义相反（销项/进项）→ 模型里必须显式 `direction`。
3. 差异全靠自由文本（882 种"注意事项"）→ 需要结构化的 `recon_exception`（类型、金额差、原因、处理人）。
4. 发票号里混入"同上""合并申请""2644…（同一笔3）" → 发票需支持 **1:N / N:1 关联**（一张发票对多行、多张发票凑一行）。
5. 商社主数据 220 行没有任务/服务内容，而结算单模板要求任务描述 → 需要"任务数据缺失"作为可查询的补录待办，而不是等到出单据才炸。

---

## 3. 端到端流程设计

### 3.1 目标流程图（工序 A–G）

```
┌──────────── 主数据域（全流程共享，唯一真相）────────────┐
│ 我方主体 · 商社（客户企业）· 任务 · 平台 + 费率阶段 · 税源地 · 部门 · 财务分工 │
└───────────────────────────┬────────────────────────────┘
                            │
[业务部月度明细]             ▼
   Excel/表格 ──► A 明细接入与清洗 ──► 批次草稿(Batch: 年月+商社+平台+主体)
                     │  (列识别/金额清洗/身份证归一/去重)
                     ▼
                B 测算与复核（个税试算、服务费只读展示）
                     │
                     ▼
                C 发放模版生成 ──► 上传平台（人工）──► 平台回单
                     │
                     ▼
                D 入机执行（lhyg-tool：预检 → 临时表 → 官方 proc → 逐行反馈）
                     │  状态回写：已入机/失败行
                     ▼
                E 单据生成（服务结算单 + 成果验收单）──► 审批/盖章/寄出
                     │
                     ▼
                F 开票与归集（销项：我方→客户；进项：平台→我方）
                     │   Invoice-Gather 抓取 + 模板回填 + 手工补录
                     ▼
                G 对账与月结（应收/实收/应付/实付/销项/进项/差异/例外）
                     │
                     ▼
                归档（批次包：明细、模版、单据、发票、对账报告）
```

### 3.2 与现状的差异（改什么、不改什么）

| 工序 | 现状 | 目标 | 改动方式 |
|---|---|---|---|
| A 清洗 | template-converter 浏览器里做，结果下载成 Excel 就断了 | 同一套 core 逻辑在服务端跑，产出**批次**入库 | 抽包复用，不重写 |
| B 测算 | TaxCalculatorWeb 手工粘贴/上传表格 | 批次明细一键试算、结果回写明细行（只读参考） | 抽引擎复用 |
| C 模版 | 浏览器导出 xlsx，人工上传平台 | 服务端按批次生成、留档、可复现 | 抽包复用 + 落档 |
| D 入机 | lhyg-tool 人工上传同一份 xlsx | 同（**保留人工确认**），但结果按批次回写 | 复用，加批次关联 |
| E 单据 | payment-build 上传 3 份 Excel | 从批次 + 主数据直接生成，无需再传 Excel | 服务化重写 |
| F 发票 | Invoice-Gather 按买方+金额匹配回填 | 增加"按批次/商社/发票号"精确关联与冲销 | 复用 + 加字段 |
| G 对账 | Excel 里人眼比 + 备注 | 自动差异 + 例外登记 + 月结快照 | 新建 |

### 3.3 批次状态机（系统的"脊梁"）

```
draft ──清洗通过──► cleaned ──生成模版──► templated ──平台回单──► dispatching
  │                   │                      │                        │
  │                   └──有错误行──► needs_fix ◄──────────────────────┘
  │                                                                   ▼
  └────────────────────────────────────────────────────────────► imported（入机完成）
                                                                    │
                              ┌─────────────────────────────────────┤
                              ▼                                     ▼
                        documented（单据已出）              invoiced（进销项齐）
                                                                    │
                                                                    ▼
                                                            reconciled（对账通过）
                                                                    │
                                                                    ▼
                                                              archived（归档）
```

规则：状态只能由**服务端**根据事实推进（导入反馈、发票到账、对账结果），不允许前端直接改；每次推进写 `batch_event`，形成可追溯时间线。

---

## 4. 系统总体架构

### 4.1 分层与进程边界

```
┌───────────────────────────────────────────────────────────────┐
│ L4 工作台（React 18 + AntD 5 + Vite）                          │
│  批次看板 / 批次详情 / 主数据维护 / 发票中心 / 对账差异 / 归档  │
└───────────────┬───────────────────────────────────────────────┘
                │ HTTP /api/v1  {code,message,data}
┌───────────────▼───────────────────────────────────────────────┐
│ L3 应用服务（NestJS，单进程多模块）                            │
│  masterdata │ settlement │ template │ import │ docs │ invoice │
│  reconciliation │ archive │ auth │ audit                       │
└───┬───────────────┬───────────────────┬───────────────┬───────┘
    │               │                   │               │
    ▼               ▼                   ▼               ▼
┌────────┐  ┌──────────────┐   ┌──────────────┐  ┌──────────────┐
│应用库   │  │公司业务库(只读)│  │Invoice-Gather │  │文件存储       │
│Postgres│  │SQL Server    │   │Python sidecar │  │本地/NAS/S3    │
│或 SQLite│  │2008 R2       │   │:8000 JSON API │  │(原件与生成物) │
│(台账)   │  │+ proc 写      │   │(独立 SQLite)  │  │              │
└────────┘  └──────────────┘   └──────────────┘  └──────────────┘
```

**三条硬边界**

1. **公司业务库**：只允许 `SELECT` + `EXEC UpdateLHYGData_new`。任何台账、发票、对账数据都不得写回公司库。
2. **应用库**：独立实例/独立文件，存批次、明细、发票、对账、审批、审计。选型建议 SQLite（单机 <10 万行/年，够用且零运维；与 Invoice-Gather 一致）→ 若要求多人并发写，再升 Postgres。**不建议**放进公司 SQL Server 实例（事故半径与权限耦合）。
3. **Invoice-Gather 保持独立进程**：Python 生态（IMAP/PDF/国密）不值得为统一语言重写；通过 HTTP JSON 契约集成，失败可降级为人工导出。

### 4.2 代码组织建议（在 lhyg-tool 的 monorepo 里扩展）

```
lhyg-tool/
├─ src/core/                (@lhyg/core，已有：类型/端口/注册表/校验/管线)
├─ packages/
│  ├─ domain/               (@lhyg/domain 新建：商社(客户企业)/平台+费率阶段/批次/发票 的纯 TS 类型与不变量)
│  ├─ template-kit/         (@lhyg/template-kit 新建：从 template-converter 抽出的 parser/mapping/clean/kb/templates/export)
│  └─ tax-engine/           (@lhyg/tax-engine 新建：从 TaxCalculatorWeb 抽出的纯计算函数，无 DOM)
├─ server/src/
│  ├─ masterdata/  settlement/  template/  import/  docs/  invoice/  recon/  archive/
├─ web/src/pages/           (工作台，复用现有 Login/ImportWizard/TemplateDownload 三页)
└─ docs/
```

抽取原则：`packages/*` 一律**零 DOM、零 storage、零框架依赖**，可被浏览器与服务端同时引用；这与 `src/core` 现有"零依赖 core"约定一致，是团队已验证的模式。

### 4.3 技术选型（沿用团队基线）

| 层 | 选型 | 理由 |
|---|---|---|
| 服务端 | Node 22 LTS + NestJS 10 + Prisma | 与 lhyg-tool 一致，团队已有工程规范（AGENTS.md） |
| Excel | ExcelJS（服务端）+ SheetJS（前端解析） | 已有依赖，不新增 |
| 应用库 | SQLite（Prisma provider 可切换）→ Postgres 预留 | 零运维，与 Invoice-Gather 一致；上量再迁 |
| 文件 | 本地目录 + 批次号命名，接口抽象后可换 S3/NAS | 现有 Invoice-Gather 已按此模式 |
| 前端 | React 18 + Vite + AntD 5 | 复用现有三页与组件 |
| 身份 | 沿用 lhyg-tool JWT + `SysUser` 登录（公司库账号） | 不新建账号体系，避免双份权限 |

---

## 5. 数据模型

### 5.1 关系图

```mermaid
erDiagram
  SERVICE_ENTITY ||--o{ MERCHANT : "签约主体"
  MERCHANT ||--o{ MERCHANT_TASK : "任务/服务内容"
  MERCHANT ||--o{ BATCH : "结算对象"
  PLATFORM ||--o{ PLATFORM_RATE : "费率阶段/版本"
  PLATFORM ||--o{ BATCH : "承接发放"
  SERVICE_ENTITY ||--o{ BATCH : "收款主体"
  BATCH ||--o{ BATCH_ITEM : "明细行"
  BATCH ||--o{ BATCH_EVENT : "状态时间线"
  BATCH ||--o{ DOCUMENT : "结算单/验收单/模版"
  BATCH ||--o{ INVOICE_LINK : ""
  INVOICE ||--o{ INVOICE_LINK : "可拆可凑"
  BATCH ||--|| RECON : "批次对账"
  RECON ||--o{ RECON_EXCEPTION : "差异项"
  MERCHANT ||--o{ APPROVAL : "成果/合同审批"
  PAYEE ||--o{ BATCH_ITEM : ""
```

### 5.2 核心表（字段只列关键）

**主数据域**

| 表 | 关键字段 | 来源 |
|---|---|---|
| `service_entity` 我方主体 | `code`(友谊对外/友谊人力/南沙友谊/佛山友谊/国合咨询/外服人才)、`full_name`、`tax_id`、`address`、`phone`、`bank_name`、`bank_account`、`invoice_kinds`、`is_branch`、`parent_code`、`accountant`、`accountant_scope` | 公司信息查询 + 财务分工 |
| `merchant` 商社（= 客户企业，同一实体） | `ssbh`(7 位编号，**与公司库 dbo.ssb 同键**)、`short_name`、`full_name`、`tax_id`、`biz_type_l1/l2`、`industry`、`segment`、`company_type`、`region`、`dept`、`channel`、`contract_rate`、`sign_entity_code`、`contract_start/end`、`default_platform_code`、`sales_invoice_kind`、`purchase_invoice_kind`、`scene`、`note`、`source` | 灵工商社资料汇总 **与** 信息一览表合并进同一行 + `ssb` 实时校对 |
| `merchant_task` 任务 | `merchant_ssbh`、`task_code`(对应 `lhygtask.id`)、`task_name`、`service_content`、`active` | 灵工商社资料汇总 + `lhygtask` |
| `platform` 平台 | `code`、`name`(身边云/移步到岗/爱信客/奥塞斯/自营/接力/商加/卓粤/芯玑…)、`settle_entity`(结算主体，如天津雅钧/河南达丰源，仅展示字段)、`aliases`(JSON：把 32 种台账写法映射到本平台)、`tax_source_code`、`active` | 发放表 + `wfzlb(lxbh='02')` |
| `platform_rate` 平台费率阶段 | `platform_code`、`stage`(阶段/版本，如 `2026H1`)、`rate`、`flat_fee`、`effective_from`、`effective_to`、`note`、`source` | 信息一览表 + 台账写法后缀（"身边云（腾石）5.7%"） |
| `tax_source` 税源地 | `code`、`name` | `cspz(lbbh='0201')` |
| `payee` 收款个人 | `id_card_hash`(唯一)、`name`、`phone`、`bank_name`、`bank_account_enc`、`bank_city`、`first_seen` | 批次明细汇总 |

> `merchant.ssbh` 直接采用公司库的 7 位商社编号作为主键，是**整套系统的锚点**（发放表、导入模板、结算单、任务清单全都用它）。
> 平台只保留一张主数据表：写法差异进 `platform.aliases`，费率差异进 `platform_rate` 的阶段记录，**不为每种标注建实体**。
> `platform_rate` 仅用于预估与对账核对，**不参与官方算费**（见 R1）。

**业务域**

| 表 | 关键字段 | 说明 |
|---|---|---|
| `batch` 结算批次 | `id`、`batch_no`（`{yyyymm}-{ssbh}-{platform_code}-{seq}`）、`ym`、`merchant_ssbh`、`service_entity_code`、`platform_code`、`platform_rate_id`、`channel`、`dept`、`status`、`gross_amount`、`net_amount`、`payable_amount`、`receivable_amount`、`currency`、`created_by`、`created_at` | 系统的核心业务对象；一次"某商社某月某平台的结算" |
| `batch_item` 明细 | `batch_id`、`row_no`、`payee_id`、`name`、`id_card_masked`、`task_code`、`tax_source_code`、`job`、`gross`(税前)、`tax`(个税)、`insurance`(商保)、`net`(实发)、`note`、`stage_status`(draft/valid/error)、`import_status`、`import_error` | 与 lhyg 导入 16 列一一对应 |
| `batch_event` | `batch_id`、`from_status`、`to_status`、`actor`、`at`、`payload` | 状态时间线，只追加 |
| `document` 交付物 | `batch_id`、`kind`(disburse_template/settlement/acceptance)、`platform_key`、`file_path`、`sha256`、`generated_at`、`generated_by`、`params` | 生成即可复现（保存参数快照） |
| `invoice` 发票 | `id`、`direction`(sales/purchase)、`invoice_no`(唯一，可空)、`category`、`amount`、`tax_amount`、`invoice_date`、`counterparty_name`、`counterparty_tax_id`、`service_entity_code`、`source`(mail/pdf/manual/import)、`status`(normal/red_flush/pending)、`pdf_path` | 销项 = 我方→客户；进项 = 平台→我方 |
| `invoice_link` | `invoice_id`、`batch_id`(可空)、`batch_item_id`(可空)、`alloc_amount`、`link_type`(exact/combo/split) | 支撑"一张发票对多行""多张发票凑一行" |
| `invoice_request` 开票申请 | `batch_id`、`direction`、`state`(pending/applied/issued/red)、`applied_at`、`issued_invoice_id`、`note` | 对应台账"平台申请开票/开票给客户"列 |
| `recon` 批次对账 | `batch_id`、`receivable`、`received`、`payable`、`paid`、`sales_invoiced`、`purchase_invoiced`、`diff_receivable`、`diff_payable`、`tolerance`(默认 0.02)、`verdict`(pass/exception)、`snapshot_at` | 一次对账 = 一条快照，可重跑 |
| `recon_exception` | `recon_id`、`type`(amount_diff/missing_invoice/missing_receipt/red_flush…)、`amount`、`reason_code`、`note`、`owner`、`resolved_at` | 把 882 种自由文本收敛成枚举 + 备注 |
| `approval` | `merchant_ssbh`、`kind`(成果/合同)、`content`、`state`、`stamped_at`、`sent_at`、`express_info` | 成果及合同审批 sheet |
| `audit_log` | `actor`、`action`、`object_type`、`object_id`、`at`、`detail` | 合规底线 |

### 5.3 金额口径（必须写进模型注释）

```
receivable   收款金额   客户付我方（含服务费）
payable      支出金额   我方付平台
gross        税前金额   个人税前合计
net          实发金额   个人到手
sales_invoice_amount    销项发票金额（应 ≈ receivable）
purchase_invoice_amount 进项发票金额（应 ≈ payable）
service_fee  服务费     = 只由官方存储过程给出，系统只存不推
```

> **红线**：`service_fee` 绝不由 TS 复刻公式。系统里只允许两类来源——官方 proc 反馈值、人工录入值（标注来源）。冲突时以 proc 为准。

---

## 6. 模块清单与复用矩阵

| # | 模块 | 来源 | 处理方式 | 影响仓库 | 验收点 |
|---|---|---|---|---|---|
| M1 | 主数据服务（商社=客户企业 / 我方主体 / 平台+费率阶段 / 税源地 / 任务） | 两份 Excel + 公司库只读 | **新建** | lhyg-tool（新增 `masterdata`）、template-converter（改为调 API） | 两表合并后单一客户主数据可查（405 ∪ 298，差集为补录待办）；32 种平台写法 100% 映射到"某平台 + 某费率阶段"，平台主数据 ≈ 10 条；与 `ssb`/`wfzlb`/`cspz` 差异报表为 0 或已登记 |
| M2 | 明细接入与清洗 | template-converter `core/parser|mapping|clean` | **抽包复用**（`@lhyg/template-kit`） | template-converter、lhyg-tool | 同一份输入，浏览器与服务端产出逐格一致（沿用现有 224 产物基线） |
| M3 | 个税测算 | TaxCalculatorWeb `tax-engine.js`/`social-insurance.js` | **抽纯函数复用**（`@lhyg/tax-engine`） | TaxCalculatorWeb、lhyg-tool | 抽样 20 组数据，站点结果与服务端结果一致；结果带政策版本号与核查状态 |
| M4 | 发放模版生成 | template-converter `core/templates` + `core/export` | **抽包复用** | 同上 | 五种平台模版由批次生成，产出与人工导出逐格一致 |
| M5 | 入机导入 | lhyg-tool `src/core` + `server/import` | **原样复用**，仅加 `batch_no` 关联与结果回写 | lhyg-tool | 人工验收清单通过；导入红线不变（禁用自动化写库测试） |
| M6 | 单据生成（结算单/验收单） | payment-build `index_enhanced.html` | **服务化重写**（TS + ExcelJS） | payment-build 退役为归档 | 用同一批历史数据重跑，与旧 HTML 产物逐格比对 |
| M7 | 发票归集 | Invoice-Gather | **保留独立服务**，加适配层（买方映射主数据、`external_ref`） | Invoice-Gather | 抓取→入库→按批次匹配全链路可用；国密解密链路零改动 |
| M8 | 发票匹配与关联 | Invoice-Gather `matching.py` | **复用算法**，扩展到批次维度 | Invoice-Gather / lhyg-tool | 1:1、1:N（拆票）、N:1（凑票）三类历史样本全部通过 |
| M9 | 台账与对账 | — | **新建** | lhyg-tool | 2816 行历史台账导入后，对账结论与人工核对一致（允许登记为已知例外） |
| M10 | 审批与归档 | — | **新建（轻量）** | lhyg-tool | 每批次可下载"批次包"（明细+模版+单据+发票+对账报告） |
| M11 | 工作台前端 | lhyg-tool `web` | **扩展**（新增 4~5 页） | lhyg-tool | 一个批次从创建到归档全程可视化 |

**明确不做的事**：不复刻算费；不做第二套发票 PDF 解析；不做第二套 Excel 导出实现；不动 `51发票` 国密解密；不改 `UpdateLHYGData_new` 与 `临时表` 约定。

---

## 7. 接口契约（`/api/v1`，沿用 `{code,message,data}`）

### 7.1 主数据

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/master/merchants?q=&dept=&channel=` | 商社（客户）检索（含费率、签约主体、任务数） |
| GET | `/api/v1/master/merchants/:ssbh` | 商社详情 + 任务清单 |
| POST | `/api/v1/master/merchants/import` | 上传两份 Excel 增量合并进同一客户主数据（**不删除**既有） |
| GET | `/api/v1/master/platforms` | 平台清单 + 当前费率阶段（合并公司库实时值与 Excel overlay） |
| GET | `/api/v1/master/platforms/:code/rates` | 某平台的费率阶段/版本历史（按生效区间） |
| GET | `/api/v1/master/service-entities` | 我方主体（含开票信息与会计） |
| GET | `/api/v1/master/drift` | **双源差异报表**（公司库 vs 本地主数据） |

### 7.2 批次与明细

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/batches` | 建批次（`ym` + `ssbh` + `platform_code` + `service_entity_code`，费率按阶段自动取值） |
| POST | `/api/v1/batches/:id/items/import` | 上传明细（xlsx/csv/pdf），服务端清洗 → 逐行状态 |
| GET | `/api/v1/batches/:id` | 批次详情（含明细分页、状态、金额汇总） |
| PATCH | `/api/v1/batches/:id/items/:rowNo` | 修正单行（保留修改痕迹） |
| POST | `/api/v1/batches/:id/validate` | 跑 lhyg 规则集预检（复用 `@lhyg/core` 的 26 条规则） |
| POST | `/api/v1/batches/:id/transition` | 状态推进（服务端校验合法性） |
| GET | `/api/v1/batches?ym=&status=&dept=` | 批次看板 |

### 7.3 生成与执行

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/batches/:id/documents/disburse` | 生成平台发放模版（`platform_key`），落 `document` |
| POST | `/api/v1/batches/:id/documents/settlement` | 生成结算单 + 验收单（拆分维度可配） |
| POST | `/api/v1/batches/:id/import/execute` | 触发入机（**人工确认后**，内部调 lhyg 导入管线） |
| GET | `/api/v1/documents/:id/download` | 下载交付物（带 sha256） |

### 7.4 发票与对账

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/invoices?direction=&ym=&ssbh=&status=` | 发票中心 |
| POST | `/api/v1/invoices/:id/links` | 关联到批次/明细行（支持部分金额） |
| POST | `/api/v1/invoices/sync` | 触发 Invoice-Gather 拉取（或拉其最新库） |
| POST | `/api/v1/batches/:id/recon/run` | 跑对账，产出 `recon` + `recon_exception` |
| GET | `/api/v1/recon/exceptions?owner=&state=` | 差异工作台 |
| POST | `/api/v1/recon/exceptions/:id/resolve` | 登记处理（枚举原因 + 备注） |

### 7.5 与 Invoice-Gather 的契约（跨语言）

沿用其现有 JSON 能力，最小新增：

```http
GET  {IG}/api/invoices?buyer=&date_from=&date_to=&page=   → 发票列表
GET  {IG}/api/stats?buyer=                                → 汇总
POST {IG}/api/match/run                                   → 模板匹配（回填发票号）
GET  {IG}/api/pdf/{invoice_id}                            → 原件
# 新增（建议）
GET  {IG}/api/invoices/by-no?no=xxx                       → 按发票号精确查（对账用）
POST {IG}/api/invoices/{id}/external-ref                  → 打批次标签
```

鉴权：内网同机部署时用共享密钥头（`X-Ops-Token`，来自 `.env`）；不允许把公司库口令或邮箱授权码放进请求。

---

## 8. 主数据双源治理（本方案最容易翻车的地方）

现状是"三份主数据"：公司业务库（权威但字段少、不可改）、两份 Excel（业务在用，字段多，但会过期）、浏览器 localStorage（template-converter 的知识库）。方案：

| 字段类别 | 权威源 | 冲突处理 |
|---|---|---|
| 商社（客户企业）编号/税号/业务类型 | 公司库 `ssb` | 以库为准，Excel 只做展示名补充；两表合并进同一 `merchant` 行 |
| 签约费率 | 公司库（`lghtfl`/`lgfyms`）+ Excel 签约费率 | 库为准；差异进 `master/drift` 报表，人工确认后写 overlay |
| 客户属性（行业/地区/发票类型/渠道/部门/合同期） | 信息一览表 + 灵工汇总 | 两表本源相同，直接合并写入同一 `merchant`；缺失项进补录清单 |
| 签约我方主体 | Excel（库字段是否具备需**只读查询核实**） | 未核实前以 Excel 为唯一源，标注 `source=excel` |
| 平台 / 费率阶段 | 公司库 `wfzlb` + 台账 32 种写法 | 平台只建 ~10 条主数据；写法差异进 `platform.aliases`，费率差异进 `platform_rate` 的阶段记录，**不新建实体** |
| 任务清单 / 服务内容 | 公司库 `lhygtask` + Excel | 库为准（导入强校验依赖它），Excel 补 `service_content` |

实现要点：
1. 每条主数据带 `source`（`db` / `excel` / `manual`）与 `updated_at`，页面上可一眼看出"这条哪来的"。
2. 提供 `/api/v1/master/drift`，把"库有 Excel 无 / Excel 有库无 / 字段值不同"三类差异列成待办，而不是靠人定期对表。
3. **写法归一不靠建实体**：`platform.aliases` 只承担"台账写法 → 平台 key"的映射（`身边云（华新）`、`身边云（腾石）5.7%` → 同一个 `platform`），费率差异落 `platform_rate` 的 `stage` + 生效区间。主数据条数不随写法增长，维护量恒定。

---

## 9. 安全、隐私与红线

| # | 红线 | 落地方式 |
|---|---|---|
| R1 | 算费只由 `UpdateLHYGData_new` 执行 | 服务费字段只存 proc 返回值/人工值；代码中禁止出现费率计算公式 |
| R2 | 公司库除 proc 外只读 | 数据访问层按"读写源"分离：`RawDbService`（只读 + proc）与 `AppDbService`（台账）；CI 静态检查禁止对公司库出现 `INSERT/UPDATE/DDL` |
| R3 | 导入链路不做自动化测试 | 沿用 lhyg-tool 现状；`batches/:id/import/execute` 在测试环境返回 403 并记录 |
| R4 | 凭据零落库 | 邮箱授权码、DB 口令、JWT secret、`X-Ops-Token` 全部 `.env`；Invoice-Gather 的 `accounts.password` 是既有技术债，建议加本地加密列（不阻塞本方案） |
| R5 | 个人信息最小化 | `payee` 表身份证/卡号加密存储，列表与日志默认脱敏（TaxCalculatorWeb 打印模块已有脱敏实现可直接借鉴） |
| R6 | 政策数据不虚标 | 个税结果必须带 `policy_version` 与 `status`（已核实/部分核实/待核实） |
| R7 | SQL Server 2008 R2 兼容 | 继续走 Prisma（已 spike 通过）；若新增库选 SQL Server，同版本约束需重新验证，故建议应用库用 SQLite/Postgres |
| R8 | 不引用旧工具任何二进制/配置 | 沿用 lhyg-tool 的替代边界条款 |

---

## 10. 分阶段落地建议

> 原则：**先把数据收口，再连流程，最后做自动化**。每阶段独立可交付、可回退，且不阻塞日常业务（Excel 通道全程保留）。

### 阶段 0 —— 主数据底座（M1）
- **做什么**：主数据表（商社一张表合并两源）+ 导入器（两份 Excel）+ 双源差异报表 + 平台写法归一与费率阶段表；`template-converter` 知识库改为"从服务端拉取 + 本地缓存"。
- **产出**：客户主数据（405 ∪ 298，单一表）/ 我方主体 14 / 平台 ~10 条 + 费率阶段记录可查；`/master/drift` 报表。
- **验收**：任取 10 个商社，人工比对 Excel 与服务端一致；32 种平台写法 100% 能落到"某平台 + 某费率阶段"，平台条数不随写法增加。
- **风险**：Excel 与公司库不一致时的"谁说了算"→ 阶段 0 只出报表，不改库、不自动覆盖。

### 阶段 1 —— 台账化（M9 前半 + 批次模型）
- **做什么**：`batch`/`batch_item` 落地；把《发放》2816 行历史数据导入为批次 + 明细；提供批次看板与 Excel 导出（保持现有工作习惯）。
- **产出**：历史台账可在系统内按年月/商社/部门查询汇总，金额口径与 Excel 一致。
- **验收**：按月合计金额与原 Excel 逐月对齐（分位一致，允许 0.02 容差并登记差异）。
- **风险**：历史数据字段缺失（无平台或费率阶段、无任务）→ 允许 `unknown` 值 + 待补录清单，不做虚假补全。

### 阶段 2 —— 明细接入 + 模版生成（M2/M4 + C 工序）
- **做什么**：抽 `@lhyg/template-kit`；批次明细上传 → 清洗 → 校验 → 生成平台模版并落档。
- **产出**：从"业务部给一份表"到"平台可导入的模版"全在系统内完成，带批次号与可追溯记录。
- **验收**：同一份输入，服务端与 `template-converter` 浏览器导出逐格一致（复用现有 compare 基线）。

### 阶段 3 —— 入机闭环（M5 + D 工序）
- **做什么**：批次直接触发 lhyg 导入（人工确认），导入反馈回写 `batch_item.import_status`；失败行进入"待修"列表。
- **产出**：入机结果可追溯到批次与个人。
- **验收**：按 lhyg-tool `docs/acceptance.md` 走人工验收；成功导入与含错导入两条路径均通过。
- **风险**：**这是唯一写公司库的环节**，必须保持人工确认 + 单人单批次 + 临时表互斥提示。

### 阶段 4 —— 单据 + 个税复核（M3/M6 + B/E 工序）
- **做什么**：`payment-build` 服务化（批次直接出结算单/验收单，逐格对齐旧产物）；`@lhyg/tax-engine` 接入，批次明细一键试算个税。
- **产出**：不再需要上传 3 份 Excel；单据随批次归档。
- **验收**：用 20 个历史批次重跑，与旧 HTML 产物逐格一致；个税结果与站点一致。

### 阶段 5 —— 发票与对账（M7/M8 + F/G 工序）
- **做什么**：Invoice-Gather 适配层（买方映射主数据、发票号精确查、批次标签）；发票中心；批次对账 + 差异工作台 + 月结快照。
- **产出**：销项/进项自动归集，批次对账一键出结论，差异枚举化。
- **验收**：用最近 3 个月历史数据回放，对账结论与人工核对一致；"多申请1分"类差异自动识别为 `amount_diff` 而非人工备注。

### 阶段 6 —— 归档与治理（M10）
- **做什么**：批次包导出（明细+模版+单据+发票+对账报告）、审批登记、审计日志、权限（部门/主体维度）。
- **产出**：一个批次从创建到归档的完整证据链。

### 阶段依赖与并行度

```
阶段0 ──► 阶段1 ──► 阶段2 ──► 阶段3 ──► 阶段4 ──► 阶段5 ──► 阶段6
            │                                  │
            └──────────► 阶段5 的发票库准备 ◄──┘（Invoice-Gather 适配可提前并行）
```

阶段 0/1 是纯数据工作，可由一人独立推进；阶段 2 与阶段 4（模版抽取 vs 单据重写）技术同源（ExcelJS + 纯函数 core），建议同一人；阶段 5 依赖 Invoice-Gather 改造，可提前启动。

---

## 11. 关键决策记录（ADR 摘要）

| # | 决策 | 备选 | 理由 |
|---|---|---|---|
| ADR-1 | 以 `lhyg-tool` 为系统骨架，扩展为业务中台 | 新建 `lhyg-ops` 仓库 | 已有 NestJS+Prisma+React+workspaces 与完整工程规范；新建仓库等于复制规范 |
| ADR-2 | Invoice-Gather 保持 Python 独立服务 | 用 TS 重写发票抓取/解析 | IMAP/PDF/国密链路已稳定且有测试，重写是纯风险无收益 |
| ADR-3 | 台账放独立应用库（SQLite→Postgres） | 写进公司 SQL Server 新库 | 与公司库物理隔离，误写半径为零；避免 2008 R2 兼容与权限耦合 |
| ADR-4 | 主数据"库为准 + Excel overlay + 差异报表" | 直接以 Excel 为唯一源 / 直接以库为唯一源 | 库字段不全且不可改，Excel 会过期；双源必须可观测而非二选一 |
| ADR-5 | 批次（Batch）作为业务主键 | 继续用 Excel 行号/发票号做关联 | 发票号存在拆票凑票与"同上"，无法承担主键 |
| ADR-6 | 服务费只存不算 | TS 复刻费率公式提升体验 | 违反团队红线，且必然与 proc 漂移 |
| ADR-7 | 抽取 core 而非复制代码 | 各仓库各自维护一份 | 已有 `template-converter` 562 单测与 224 产物基线，复制即失去回归保护 |

---

## 12. 附录

### A. Excel → 模型字段映射（摘要）

| Excel 列 | 目标表.字段 |
|---|---|
| 灵工·商社编号 | `merchant.ssbh`（客户主键，唯一） |
| 灵工·商社简称/全称 | `merchant.short_name` / `full_name` |
| 灵工·纳税人识别号 | `merchant.tax_id` |
| 灵工·签约费率 | `merchant.contract_rate` |
| 灵工·签约友谊公司主体 | `service_entity.code`（经名称归一） |
| 灵工·任务名称/服务内容 | `merchant_task.task_name` / `service_content` |
| 灵工·渠道/所属部门/合同起止 | `merchant.channel` / `dept` / `contract_start|end` |
| 一览表·公司名称/简称/行业/地区 | `merchant.full_name` / `short_name` / `industry` / `region`（与灵工表**同一行**合并） |
| 一览表·现使用平台 / 平台费率 | `merchant.default_platform_code` + `platform_rate.rate`（按阶段，与 `wfzlb` 比对） |
| 一览表·开给客户的发票类型 | `merchant.sales_invoice_kind` |
| 总办·发放·收款单位 | `batch.service_entity_code` |
| 总办·发放·平台 | `platform`（写法经 `aliases` 归一，不建新实体）；费率差异落 `platform_rate` 阶段 |
| 总办·发放·发票号（第 1 个类目侧） | `invoice(direction=sales).invoice_no` |
| 总办·发放·平台开票号 | `invoice(direction=purchase).invoice_no` |
| 总办·发放·注意事项 | `recon_exception.note`（并尝试归枚举） |
| 总办·公司信息查询·账号/开户行 | `service_entity.bank_account` / `bank_name` |
| 总办·财务分工 | `service_entity.accountant` / `accountant_scope` |
| 总办·成果及合同审批 | `approval` |

### B. 术语对照

| 术语 | 含义 |
|---|---|
| 商社（客户企业） | **同一实体**：7 位编号，对应公司库 `dbo.ssb`；既是合同/结算单元，也是客户档案 |
| 我方主体 | 收款与开票的友谊系公司（含分公司） |
| 平台 | 灵工服务商（身边云、移步到岗、爱信客…），一条主数据 |
| 费率阶段 | 同一平台在不同阶段/版本的费率（`platform_rate`），台账里的"身边云（腾石）5.7%"即某个阶段 |
| 批次 | 某商社 + 某月 + 某平台的一次结算，系统主键 |
| 入机 | 把发放数据写入公司业务库（官方存储过程） |
| 销项 / 进项 | 我方→客户的发票 / 平台→我方的发票 |
| 拆票 / 凑票 | 一张发票对多行 / 多张发票对一行 |

### C. 本方案依据的事实清单

- 五个仓库的目录、README、`docs/`、核心源码（`db.py` 建表、`registry.ts` 注册表、`API.md`、`spec-model.ts`、`batch-parse.js` 列识别、`index_enhanced.html` 字段映射）。
- 两份 Excel 的 sheet 结构、表头、行数、字段取值分布与空值率（见 §2.1/§2.3 的实测数字）。
- 未核实项已显式标注：`ssb` 是否含"签约主体/渠道/部门/合同起止"字段，需以只读查询确认后再定主数据权威源。
