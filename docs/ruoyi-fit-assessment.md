# 若依（RuoYi）框架适配性评估

> **评估对象**：RuoYi-Vue、RuoYi-Vue3、RuoYi-Cloud、RuoYi-Vue-Plus、RuoYi-Flowable 类分支、yudao（RuoYi-Vue-Pro）作为对照。
> **对照基准**：[system-integration-design.md](./system-integration-design.md)（业务与数据模型）+ [tech-stack-open-source.md](./tech-stack-open-source.md)（开源优先技术栈）。
> **评估日期**：2026-12（版本与维护状态以评估时仓库公开信息为准，落地前必须复核，见 §8 不确定项）。

---

## 决策（最终，2026-12）

> **不采用若依（任何分支），改为自建精简后台壳。** 以下 §0–§9 为决策依据，原样保留（其中"路线 A：以 RuoYi-Vue-Plus 作壳"已被否决，仅作过程记录）。

### 理由

1. **覆盖度错位**：若依的强项是通用后台管理（约 90%），而本系统真正的难点——模块化边界、多维数据权限、合规审计、状态机、出单、国密——覆盖度只有 5%~20%。等于"买了不需要的，缺了最关键的"。
2. **最贵的不是壳，是防腐化**：采用若依的真实成本不在授权（MIT/Apache，免费），而在"技术分层诱导写代码"+"改框架即锁死升级"。壳本身只有 6 项通用能力，自建量可控。
3. **权限模型冲突**：`@DataScope` 只支持部门一维，且以 SQL 字符串拼接注入，与"主体/商社/渠道/部门四维 + 全部参数化"的红线直接冲突，接入即需重写，复用价值有限。
4. **审计零复用**：`sys_oper_log` 不可篡改、无留存策略、无四眼，必须整体替换为自有审计表，这一块等于没有复用。
5. **小团队更怕"看不懂的代码"**：自建壳代码量小、全链路可控，排障、等保整改、密评沟通成本都更低。

### 自建范围（只做这 6 项，不扩）

| # | 能力 | 实现要点 | 明确不做 |
|---|---|---|---|
| 1 | **登录** | Spring Security + JWT（或服务端会话）+ 图形验证码 + TOTP 双因子；密码 BCrypt 存储 | 不自建 OAuth2 授权服务器（对接 Keycloak 或集团 IdP） |
| 2 | **用户 / 角色 / 菜单** | `sys_user` / `sys_role` / `sys_menu` / `sys_user_role` / `sys_role_menu`；前端动态路由由菜单树生成；按钮级权限用权限码 | 不做多租户；不做组织架构树（组织来自 HR/4A） |
| 3 | **字典** | `sys_dict_type` / `sys_dict_data` + 本地缓存 + 前端 `useDict`；批量状态/类型/原因码统一走字典 | 不做在线表单设计器 |
| 4 | **文件上传** | `FileStorage` 接口（本地实现 → 可换 S3 协议）；SHA256 校验 + 类型/大小白名单 + ClamAV 异步扫描 | 不做分片/秒传（量级不需要） |
| 5 | **Excel 导出** | EasyExcel 流式 + 异步任务中心；导出强制走同一套数据权限 + 水印（含操作人与时间）+ 留痕 | 不做通用报表引擎（用 poi-tl 模板出单） |
| 6 | **审计表** | `audit_log`（`prev_hash`/`row_hash` 哈希链）+ 登录日志 + 操作流水 + 每日摘要归档至只读介质 | 不采购第三方审计产品；不把审计与业务同库 |

另加一项**数据权限**（属于壳的必要组成）：`sys_role_scope`（主体 / 部门 / 渠道 / 商社四维）+ 查询拦截器（条件构造器、参数化），替代若依 `@DataScope` 的 SQL 拼接方式。

### 明确不做（防止"自建壳"膨胀成自研框架）

- ❌ 工作流引擎 → 用现有 Flowable 7，或阶段早期先用自研状态机 + 审批表；
- ❌ 报表引擎 → poi-tl 模板 + JasperReports（仅在复杂报表时）；
- ❌ 代码生成器 → 页面手写更快更可控，且不会诱导技术分层；
- ❌ 组织架构 / 岗位管理 → 来自 HR 或 4A；
- ❌ 消息中心 / 站内信 / 定时任务可视化 → 用 PowerJob 与邮件/企业微信通知。

### 影响

| 项 | 变化 |
|---|---|
| 后端 | Spring Boot 3 标准分层 + ArchUnit 模块边界；**不再有"框架目录只读"约束**（因为没有了外部框架） |
| 前端 | **Vue 3 + Element Plus 开源模板二次开发**（优先 vue-pure-admin / vue-element-plus-admin，MIT），剥离演示模块与自带权限实现，只保留布局、主题、基础组件 |
| 依赖 | 组件数不变（仍按 [tech-stack-open-source.md](./tech-stack-open-source.md) §1 的"≤8"纪律） |
| 净工作量 | 等于"若依接入 + 改造"的量级，但省掉后续全部框架对抗成本；一次性投入换取长期可控 |

> **同步说明**：[tech-stack-open-source.md](./tech-stack-open-source.md) §4.3 已同步"后台壳自建 + 开源模板"的结论；其余组件选型不变。

### 复核触发条件（出现任一情况可重新评估）

1. 后台管理页面需要 10+ 个 CRUD 页面快速铺开；
2. 集团要求统一技术底座 / 已有统一脚手架；
3. 团队扩到 5 人以上，需要标准化工程模板；
4. 自建壳的实际工作量显著超出预期（连续两个里程碑超支）。

---

## 0. 评估结论（决策依据，其中"路线 A"已否决）

**一句话**：若依能覆盖"后台管理系统"的 60%，但覆盖"本系统架构需求"的不足 30%。**不建议把若依当作架构基座，建议把它当作"后台外壳脚手架"选择性复用。**

| 判断 | 结论 |
|---|---|
| 是否采用 | ~~采用，但只采用"壳"~~ → **最终：不采用（见文首决策）** |
| 选哪个 | **RuoYi-Vue-Plus**（dromara 社区版，Spring Boot 3 + JDK 17/21 + MyBatis-Plus + Sa-Token + Vue3/TS） |
| 不选哪个 | ❌ RuoYi-Vue（Vue2 + Spring Boot 2.5，两代 EOL）；❌ RuoYi-Cloud（微服务过重，组件数直接破 8）；❌ RuoYi-Flowable 类分支（维护者少、Flowable 版本旧、与上游脱节） |
| 直接复用 | 登录鉴权壳、菜单/角色/字典/部门、代码生成器（**只生成 CRUD，不生成领域模型**）、Excel 工具、分页与统一响应 |
| 必须自建 | 模块化边界（Spring Modulith 或 ArchUnit 约束）、多维度数据权限、审计哈希链/WORM/四眼、业务状态机、批次与对账模型、报表出单与 OFD、国密 |
| 必须替换 | `@DataScope` 的 SQL 字符串拼接式数据权限；`sys_oper_log` 作为合规审计；默认单库 MySQL 脚本 |
| 最大坑 | ① 框架代码与业务代码混写 → 永远无法跟随上游升级；② 权限只有"部门"一维；③ 审计不可合规；④ 代码生成器会强化"技术分层"而非"领域模块" |

**推荐路线（三选一，评估阶段的建议；最终已选路线 B）**：

| 路线 | 适用 | 说明 | 结论 |
|---|---|---|---|
| A. RuoYi-Vue-Plus 作壳 + 领域层自建 | 1~2 人、要最快跑出可用系统 | 框架目录只读、业务全部新建模块，边界用 ArchUnit 钉死 | ❌ 已否决（防腐化成本高于自建） |
| **B. 全新轻量骨架自建** | 追求架构干净、能接受多花基础开发 | Spring Boot 3 + 自建 6 项通用能力 + Vue3 开源模板，无历史包袱 | ✅ **最终采用** |
| C. 只做后台管理端 | 主系统另建 | 若依只用于"主数据维护 + 字典 + 用户管理" | ❌ 不采用（两套系统维护成本更高） |

---

## 1. 评估基线（版本与技术栈）

| 分支 | 后端 | 前端 | 权限方案 | 许可证 | 维护状态（评估时） | 适配本方案 |
|---|---|---|---|---|---|---|
| **RuoYi-Vue**（官方） | Spring Boot 2.5.x | Vue 2 + Element UI | Spring Security + JWT | MIT | 稳定但版本线老（Boot 2.5 已过支持期；Vue 2 已于 2023-12 停止维护） | ❌ 不推荐 |
| **RuoYi-Vue3**（官方） | Spring Boot 2.5.x | Vue 3 + Element Plus | 同上 | MIT | 前端已升级，后端仍是 2.5 线 | ⚠️ 前后端版本错配 |
| **RuoYi-Cloud**（官方） | Spring Cloud Alibaba（Nacos/Sentinel/Gateway） | Vue 2/3 | Spring Security + OAuth2/JWT | MIT | 微服务版，组件多 | ❌ 组件数超标 |
| **RuoYi-Vue-Plus**（dromara 社区） | Spring Boot 3.x + JDK 17/21 | Vue 3 + TS + Element Plus | **Sa-Token** | Apache 2.0（需复核保留版权条款） | 活跃，跟随 Boot 3 线 | ⚠️ 曾是备选，最终不采用 |
| **RuoYi-Cloud-Plus**（dromara） | Spring Cloud Alibaba + Boot 3 | Vue 3 + TS | Sa-Token | Apache 2.0 | 活跃 | ⚠️ 同 Cloud，过重 |
| **RuoYi-Flowable / -Plus 分支** | Boot 2.x/3.x 不一 | 不一 | 不一 | 多为 MIT/Apache | **分散、质量参差、部分停更** | ❌ 不作基座，改为自行集成 Flowable |
| **yudao（RuoYi-Vue-Pro）** | Spring Boot 3.x + JDK 17/21 | Vue 3 + TS | Spring Security + 自研 | MIT（社区版） | 非常活跃，功能最全（含 BPM/Flowable） | ⚠️ 备选：功能全但代码量大 |

> **许可证提示**：RuoYi 官方系为 MIT（可商用、需保留版权声明）；RuoYi-Vue-Plus 为 Apache 2.0（附加"保留作者版权信息"要求，具体条款须以仓库 `LICENSE` 与 `README` 声明为准）；yudao 社区版为 MIT，但其"企业版/商业模块"边界需单独确认。**企业内网自用一般不触发分发义务，但对外交付或二次分发必须逐条复核。**

---

## 2. 逐项适配性核对

图例：✅ 满足 ｜ ⚠️ 部分满足（需扩展） ｜ ❌ 不满足（需自建） ｜ 工作量：小 / 中 / 大

| # | 架构需求 | RuoYi（最佳分支）现状 | 判定 | 差距与要做的事 | 工作量 |
|---|---|---|---|---|---|
| 1 | **模块化边界**（Spring Modulith / 限界上下文） | 按技术分层切包（controller/service/mapper/domain），Maven 多模块也只是 framework/common/system/admin 这种技术切分 | ❌ | 另建 `domain-*` 业务模块（settlement/invoice/recon），用 ArchUnit 强制"不得跨模块直接调用 mapper"；是否引入 Spring Modulith 由团队定 | 中 |
| 2 | **事件驱动**（领域事件 + Outbox） | 无领域事件机制；Vue-Plus 有 Redis 队列/Redisson，但非事件模型 | ❌ | 自建 `DomainEvent` + `@TransactionalEventListener` + `outbox` 表 + 补偿任务 | 小~中 |
| 3 | **身份权限：RBAC** | 用户-角色-菜单-按钮，完备且成熟 | ✅ | 直接用 | — |
| 4 | **身份权限：ABAC / 多维数据权限** | `@DataScope` 只支持"部门"一维（全部/自定义/本部门/本部门及以下/本人），且以**拼接 SQL 字符串**注入 `params.dataScope` | ❌ | 需要"主体(service_entity) + 商社归属 + 渠道 + 部门"四维；建议改为"查询拦截器 + 条件构造器"，**不再拼接 SQL 字符串**（同时消掉注入面） | 中 |
| 5 | **4A 单点 / 双因子** | 无 OIDC/SAML 联邦；无 MFA（账号密码 + 图形验证码 + JWT/Sa-Token） | ❌ | 自建 OIDC 客户端或前置 Keycloak（Keycloak 做 broker，RuoYi 只做本地账号降级）；TOTP 双因子需自接入 | 中 |
| 6 | **审计：操作日志** | `sys_oper_log` + AOP `@Log` 注解，字段较全（模块/方法/参数/结果/IP/耗时） | ⚠️ | 骨架可留，但**必须改为只追加 + 与业务库分离 + 哈希链** | 小 |
| 7 | **审计：哈希链 / WORM / 留存 ≥6 个月** | 无。日志表可被管理员删除，无留存策略 | ❌ | 自建：`audit_log(prev_hash,row_hash)` + 每日摘要落只读介质 + 归档任务 + 删除权限回收 | 中 |
| 8 | **四眼原则 / 二次鉴权** | 无 | ❌ | 在服务端对"入机执行/开票申请/红冲/例外核销"强制"发起人≠复核人"，并落审计 | 小 |
| 9 | **审批：Flowable** | 原版无工作流；`RuoYi-Flowable` 类分支自带但版本旧、维护分散 | ⚠️ | **不采用分支自带集成**，在选定基座上引 Flowable 7 官方 starter 自行集成（引擎表独立 schema） | 中 |
| 10 | **审批：业务状态机双轨** | 无此概念（有流程就改业务状态，常见反模式） | ❌ | 自建 `batch.status` 状态机 + `batch_event`；流程引擎只携带 `businessKey`，审批结果通过领域事件驱动业务状态 | 中 |
| 11 | **主数据与批次模型** | 不提供业务建模；但**主子表代码生成器**正好匹配 `batch` + `batch_item` | ⚠️ | 用生成器生成 CRUD 外壳，**领域模型与不变量手写**（生成器产物只当 DTO/脚手架） | 小 |
| 12 | **报表出单** | 有 `ExcelUtil`（POI 封装）导出，无报表引擎、无 Word 模板、无 OFD | ❌ | 自建 poi-tl 模板出单 + PDFBox + ofdrw（OFD）；复杂报表 JasperReports | 大 |
| 13 | **国密（SM2/SM3/SM4、国密 TLS）** | 无。密码用 BCrypt，传输用普通 TLS | ❌ | 接 Bouncy Castle + Tongsuo；密评所需硬件模块与开源无关（见 §7） | 中 |
| 14 | **等保三级基础项** | 有验证码、XSS 过滤、接口限流（Vue-Plus）、MyBatis `#{}` 参数化、密码加密 | ⚠️ | 区域边界、集中审计、备份恢复、个人信息保护仍需按等保清单补齐 | 中 |
| 15 | **信创数据库（openGauss/达梦/金仓）** | 官方脚本以 MySQL 为主，附带 Oracle/PostgreSQL/SQLServer 版本；openGauss 走 PG 脚本可适配，达梦/金仓需自调 | ⚠️ | 建方言层；`sys_*` 系统表 SQL 需逐条跑通；分页与 `ON CONFLICT` 需替换 | 中 |
| 16 | **组件数与运维成本** | 强依赖 Redis（Sa-Token/缓存）+ Druid + Quartz（可选）+ 前端 Node 构建 | ⚠️ | Redis 是硬依赖（与"组件数上限 8"冲突时需接受，或用 Valkey）；Quartz 可不用 | 小 |
| 17 | **单人维护可行性** | 中文文档齐全、代码生成器提效明显、社区案例多 | ✅ | 这是**选它的主要理由** | — |

**汇总**：17 项中 ✅ 2 项、⚠️ 6 项、❌ 9 项。**它的强项集中在"后台通用管理"，弱项正好是本系统的核心（模块化、多维权限、合规审计、状态机、出单、国密）。**

---

## 3. 关键差异的深入说明

### 3.1 模块化：若依的分层会"诱导"你写出不可拆的代码

若依的目录是 `controller → service → mapper`，业务一多就会出现 `BatchServiceImpl` 里同时操作批次、发票、对账、审批四张表——这正是我们想避免的。Spring Modulith 的价值不是"新技术"，而是**用测试守住"模块只能通过接口交互"**。

**改造方式（不改框架，只加约束）**：

```
ruoyi-admin        （壳：登录、菜单、字典、代码生成）—— 允许依赖业务模块
  └ domain-settlement  （batch / batch_item / batch_event）
  └ domain-invoice     （invoice / invoice_link / invoice_request）
  └ domain-recon       （recon / recon_exception）
  └ domain-document    （document / 模板 / 出单）
  └ domain-masterdata  （merchant / platform / platform_rate）
  └ infra-legacy       （SQL Server 只读 + proc 调用）
```

ArchUnit 规则（三条就够）：

```java
// 1) 业务模块之间只能通过 api 包交互
noClasses().that().resideInAPackage("..settlement.internal..")
    .should().dependOnClassesThat().resideInAPackage("..invoice.internal..");
// 2) 禁止业务模块直接依赖框架的分层包
noClasses().that().resideInAPackage("..domain..")
    .should().dependOnClassesThat().resideInAPackage("..framework..");
// 3) 禁止任何人对公司库出现写操作
noClasses().should().callMethodWhere(nameMatching("(insert|update|delete).*Legacy.*"));
```

### 3.2 权限：若依的 `@DataScope` 不能直接用于本系统

- 它只认 `dept_id`（用户所属部门 + 角色数据范围），本系统还要按 **我方主体**、**商社归属**、**渠道** 过滤；
- 更关键的是它把权限拼成 SQL 片段塞进 `params.dataScope`，再在 XML 里 `${params.dataScope}`——**这是字符串拼接**，并发与注入面都不可控，与我们"全部参数化"的红线冲突。

**替换方案**：自定义 `DataScopeInterceptor`，在 MyBatis 执行前改写 `WHERE` 条件（用条件构造器，参数化），权限规则读 `sys_role_scope` 表（主体/部门/渠道/商社四级），并支持"我负责的商社"动态列表。

### 3.3 审计：`sys_oper_log` 只能当"操作流水"，不能当"合规审计"

| 合规要求 | `sys_oper_log` | 需补 |
|---|---|---|
| 不可篡改 | 普通表，管理员可删改 | 哈希链 + 只追加 + 权限回收 |
| 留存 ≥6 个月 | 无策略，常被手工清理 | 分区 + 归档任务 + 只读介质 |
| 与业务库分离 | 同库同实例 | 独立 schema/独立实例 |
| 关键操作四眼 | 无 | 服务端强校验 + 双人留痕 |
| 审计查询本身留痕 | 无 | "查审计也要记审计" |

**结论**：保留 `sys_oper_log` 作为排障流水；新建 `audit_log` 作为合规审计，两者共存不冲突。

### 3.4 审批：不要用 `RuoYi-Flowable` 分支，自己集成

这类分支的通病：① Flowable 版本停留在 6.x；② 与若依上游版本脱节，升级时冲突严重；③ 把流程状态直接写进业务表（正是我们要避免的双轨问题）。

**做法**：在选定基座上引 `flowable-spring-boot-starter-process`（7.x），引擎表放独立 schema；业务流程只通过 `businessKey` 关联；审批结论以事件形式回写 `batch_event`。

### 3.5 代码生成器：用得快，但要用对

- ✅ 适合：主数据维护页、字典页、简单 CRUD、导入导出页；
- ❌ 不适合：`batch`（有状态机与不变量）、`recon`（有勾稽计算）、`invoice`（有拆票凑票关系）；
- 建议：生成后**把生成的 Entity 降级为 DTO**，领域对象手写，否则业务规则会散落在 setter 里。

### 3.6 数据库：能跑，但要提前适配

- openGauss 基于 PG 内核，用 RuoYi 的 PostgreSQL 脚本起步可行性较高，但 `sys_*` 表里的 `ON CONFLICT`、自增序列、`DATE_FORMAT`→`to_char` 等要逐条改；
- 达梦/金仓需要更多方言调整（分页、`MERGE`、大小写敏感）；
- **别用 MySQL 开发完再迁**——这是我们前面已经定过的原则，若依默认脚本会诱导你反向走。

---

## 4. 版本/分支对比矩阵

| 维度 | RuoYi-Vue | RuoYi-Vue3 | RuoYi-Cloud | **RuoYi-Vue-Plus** | Cloud-Plus | RuoYi-Flowable 类 | yudao |
|---|---|---|---|---|---|---|---|
| Spring Boot | 2.5.x | 2.5.x | 2.x/3.x | **3.x** | 3.x | 混 | 3.x |
| JDK | 8/11 | 8/11 | 8/11 | **17/21** | 17/21 | 混 | 17/21 |
| 前端 | Vue2 | Vue3 | Vue2/3 | **Vue3+TS** | Vue3+TS | 混 | Vue3+TS |
| 权限 | Security+JWT | 同 | Security+OAuth2 | **Sa-Token** | Sa-Token | 混 | Security+自研 |
| 工作流 | 无 | 无 | 无 | 可选（Warm-Flow/Flowable 模块） | 可选 | ✅ 自带 | ✅ 自带 BPM |
| 多租户 | 无 | 无 | 无 | ✅ | ✅ | 混 | ✅ |
| 组件数 | 低 | 低 | **高**（Nacos/Sentinel…） | 中 | 高 | 中 | 中 |
| 代码量 | 小 | 小 | 大 | 中 | 大 | 中 | **很大** |
| 许可证 | MIT | MIT | MIT | Apache 2.0 | Apache 2.0 | MIT/Apache | MIT |
| 单人上手 | 易 | 易 | 难 | **较易** | 难 | 中 | 中（内容多） |
| 结论 | ❌ | ⚠️ | ❌ | ⚠️ 曾备选 | ⚠️ | ❌ 不作基座 | ⚠️ 备选 |

**关于 yudao 的取舍**：功能最全（自带 Flowable BPM、报表、多租户、更细的数据权限），如果时间紧且愿意吃"大而全"的复杂度，它是比 RuoYi-Flowable 分支更靠谱的选择；但代码量大、学习曲线陡，与"单人维护 + 组件最少"的目标有张力。

---

## 5. 若采用（路线 A）的落地方案 —— **已否决，仅作参考**

### 5.1 目录与边界

```
ruoyi-admin/            ← 壳（登录、菜单、字典、代码生成、监控）  【只读，不改】
ruoyi-framework/        ← 框架（安全、数据源、拦截器）             【只读，仅加扩展点】
ruoyi-common/           ← 工具                                            【只读】
domain-masterdata/      ← 新建：商社（=客户企业）/平台/费率阶段/任务
domain-settlement/      ← 新建：batch / batch_item / 状态机 / 清洗
domain-invoice/         ← 新建：invoice / link / request
domain-recon/           ← 新建：recon / exception / 勾稽
domain-document/        ← 新建：模板 / 出单 / OFD
domain-audit/           ← 新建：audit_log / 哈希链 / 摘要
infra-legacy/           ← 新建：SQL Server 只读 + 存储过程
infra-crypto/           ← 新建：BC + SM2/SM3/SM4 + 密钥
```

**铁律**：`ruoyi-*` 三个目录**不改代码**，所有定制通过扩展点（自定义拦截器、`@Bean` 覆盖、SPI）实现。这条纪律决定未来能否升级。

### 5.2 分阶段改造顺序

| 顺序 | 动作 | 目的 |
|---|---|---|
| 1 | 建 `domain-*` 空模块 + ArchUnit 规则 + CI 门禁 | 先立边界，再写业务（顺序反了必失败） |
| 2 | 换库：MySQL 脚本 → openGauss/PG 脚本，跑通登录与菜单 | 避免"最后再迁库" |
| 3 | 替换数据权限实现（条件构造器 + 多维范围表） | 消掉 SQL 拼接与越权风险 |
| 4 | 新建 `audit_log` + 哈希链 + 归档任务 | 合规前置，不等测评 |
| 5 | 建 `batch` 状态机 + `batch_event` | 业务主干 |
| 6 | 引 Flowable（独立 schema）+ businessKey 双轨 | 有复杂审批时再上 |
| 7 | 国密接入（SM4 列加密先行，国密 TLS 后置） | 与密评节奏对齐 |
| 8 | 出单（poi-tl）+ OFD（ofdrw） | 交付物闭环 |

---

## 6. 必须自建 / 必须替换清单

| 类型 | 项目 | 说明 | 工作量 |
|---|---|---|---|
| 替换 | `@DataScope` 数据权限 | 拼接 SQL → 条件构造器 + 多维范围 | 中 |
| 替换 | `sys_oper_log` 定位 | 降级为排障流水，合规审计另建 | 小 |
| 替换 | 默认 MySQL 建表脚本 | 改 openGauss/PG，建方言层 | 中 |
| 替换 | 分支自带 Flowable 集成 | 自行集成 Flowable 7 + 独立 schema | 中 |
| 自建 | 模块边界与 ArchUnit 门禁 | 防腐化 | 小 |
| 自建 | 领域事件 + Outbox | 跨系统最终一致 | 小 |
| 自建 | 审计哈希链 + WORM 归档 + 四眼 | 等保刚需 | 中 |
| 自建 | 业务状态机 + `batch_event` | 与流程引擎双轨 | 中 |
| 自建 | 多维数据权限范围表 | 主体/商社/渠道/部门 | 中 |
| 自建 | 主数据漂移比对、批次勾稽、对账引擎 | 业务核心 | 大 |
| 自建 | 出单（poi-tl/POI）+ PDF + OFD | 报表与档案 | 大 |
| 自建 | 国密（SM 算法、国密 TLS、密钥管理） | 密评前置 | 中 |
| 自建 | 双因子（TOTP）与 SSO 联邦 | 等保身份鉴别 | 中 |

---

## 7. 坑清单（按踩到概率排序）

| # | 坑 | 说明 | 规避 |
|---|---|---|---|
| 1 | **改框架代码 → 永久锁死升级** | 一旦改了 `ruoyi-framework`，上游更新就再也合不进来；若依系升级频繁（尤其 Plus） | 三目录只读 + 扩展点优先；必须改时记录 patch 并在升级时重放 |
| 2 | **权限只有部门一维** | 业务要按主体/商社/渠道过滤，硬塞进 `dept` 会语义扭曲 | 另建范围表与拦截器，不动 `@DataScope` 语义 |
| 3 | **审计不合规** | 有日志 ≠ 可过等保：可删、无链、无留存 | 审计独立建表 + 只追加 + 归档 |
| 4 | **版本线老化** | 官方 RuoYi-Vue 仍停 Boot 2.5 / Vue2（Vue2 已停维护） | 选 Vue-Plus（Boot 3 + Vue3） |
| 5 | **微服务版过重** | Cloud 版引入 Nacos/Sentinel/Seata，组件数直接破 8，单人无法运维 | 坚决不用 Cloud 版 |
| 6 | **工作流分支质量参差** | `RuoYi-Flowable` 分散、版本旧、与上游脱节 | 不用分支，自己集成引擎 |
| 7 | **代码生成器诱导技术分层** | 生成的 `XxxServiceImpl` 会变成大杂烩 | 生成物只当 DTO/脚手架，领域对象手写 |
| 8 | **默认依赖 Redis 与 Druid** | 组件数增加；Druid 历史上有过公开漏洞（监控页未授权等） | 用 Valkey 替代 Redis；Druid 关闭监控页或换 HikariCP |
| 9 | **安全补丁滞后** | 若依系历史出现过若干公开漏洞（SQL 注入、定时任务、文件上传类），分支越偏补丁越慢 | 只用主流分支；订阅公告；Trivy + 依赖扫描进 CI |
| 10 | **许可证条款细节** | MIT 需保留版权声明；Vue-Plus 的 Apache 2.0 附加"保留作者信息"要求；yudao 社区版/企业版边界 | 交付前法务复核 `LICENSE`；保留版权页 |
| 11 | **未针对信创库验证** | 官方无 openGauss/达梦脚本，属"能改"而非"已验证" | 立项即跑通登录+菜单+代码生成三件套 |

---

## 8. 不确定项（必须在选型复核时确认）

1. RuoYi-Vue-Plus 当前版本对 **JDK 21** 与 **Spring Boot 3.x 具体小版本**的支持程度；
2. 是否内置 **MFA/双因子**（Sa-Token 有 2FA 扩展，但若依是否已接需确认）；
3. 官方是否提供 **openGauss / 达梦 / 金仓** 的建表脚本或社区适配分支；
4. `RuoYi-Vue-Plus` 的 `LICENSE` 与 `README` 中"版权保留/商用限制"的具体措辞；
5. `RuoYi-Cloud` 是否已升级到 Spring Boot 3 线；
6. `RuoYi-Flowable` 各分支的 Flowable 版本、最近提交时间与维护者数量；
7. yudao 社区版与商业版的功能切分边界（BPM、报表是否在社区版内）；
8. 各分支对 **Vue 2 EOL** 的处理（是否有仍在维护的 Vue2 分支被误用）。

> 以上均属"版本事实"，会随上游更新变化，**以落地当日的仓库与官方文档为准**，本文不锁定具体小版本号。

---

## 9. 与两份技术栈文档的关系

- 本文不改变 [tech-stack-open-source.md](./tech-stack-open-source.md) 的组件选型（openGauss、Flowable、Keycloak、poi-tl、Tongsuo 等）；
- 最终决策为**自建精简壳**后，后台管理这一层由自研 6 项通用能力承担（见文首"自建范围"），前端基于 Vue 3 + Element Plus 开源模板二次开发；
- **不受影响、也不得妥协的部分**：模块化边界、审计合规、多维数据权限、批次状态机、算费红线（只调 `UpdateLHYGData_new`）、公司库只读。

---

## 附录：一页纸决策卡

```
需求 →  若依覆盖度
─────────────────────────────────────────
后台通用管理（登录/菜单/角色/字典/CRUD）   ██████████  90%  ✅ 直接用
代码生成提效                              ████████    80%  ✅ 用（限 CRUD）
基础安全（密码/验证码/XSS/参数化）          ██████      60%  ⚠️ 补
信创数据库                                ████        40%  ⚠️ 自己适配
模块化边界 / 事件驱动                      ██          15%  ❌ 自建
多维数据权限                              ██          20%  ❌ 替换
合规审计（链/WORM/留存/四眼）              █           10%  ❌ 自建
审批 + 业务状态机双轨                      █           10%  ❌ 自建
报表出单 / OFD                            ▏            5%  ❌ 自建
国密 / 密评                               ▁            0%  ❌ 自建
─────────────────────────────────────────
结论：当"壳"用，不当"地基"用。
```
