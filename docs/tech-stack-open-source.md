# 灵工业务管理系统 · 技术栈方案（开源优先版）

> **文档定位**：与 [tech-stack-proposal.md](./tech-stack-proposal.md)（国企商业栈版）并列的**落地版**。业务工序（A–G）、数据模型（`merchant` / `platform` / `batch` / `invoice` / `recon`）、安全红线（算费只由官方存储过程、公司库只读）完全一致，**只替换技术组件**。
> **触发约束**：当前**无公司预算与团队支持**，需在满足等保三级与信创要求的前提下，把授权成本压到接近零。
> **一句话结论**：功能全部可用开源实现；**唯一无法用开源绕过的硬成本是"密评 + 商用密码产品"与"等保测评费"**，其余都能用开源 + 自建替代，代价是人力与运维复杂度。

---

## 0. 结论摘要

| 决策域 | 开源优先选型 | 许可证 | 与商业版差异 |
|---|---|---|---|
| 数据库（OLTP） | **openGauss**（生产）/ **PostgreSQL**（开发与测试基线） | Mulan PSL v2 / PostgreSQL License | 替代达梦/金仓；需自建运维与备份脚本 |
| 数据库（OLAP） | **暂不引入**；先用 PG 物化视图/汇总表，量大再用 **Apache Doris** | Apache 2.0 | 少一个组件，后期可加 |
| 后端 | **Java 21 OpenJDK + Spring Boot 3.x + MyBatis-Plus + Flowable 7** | Apache 2.0 | 与商业版一致（本来就开源） |
| 前端 | **Vue 3 + Vite + Element Plus + ECharts**；后台壳自建，以开源中后台模板（MIT）为起点 | MIT / Apache 2.0 | 一致；不引入若依/低代码平台 |
| 缓存 | **Valkey**（Redis 7.2 的 BSD 分支） | BSD-3-Clause | **替代 Redis 7.4+**（已改 RSALv2/SSPL） |
| 消息 | **不引入 MQ**；用 Outbox 表 + 定时轮询；量大再上 **RocketMQ** | Apache 2.0 | 组件数减一 |
| 工作流 | **Flowable 7 引擎 + bpmn-js 建模页**（或极简场景自研状态机） | Apache 2.0 / MIT | 官方可视化设计器为商业版，需自建 |
| 身份权限 | **Keycloak**（或国产 **MaxKey**）+ Spring Security + Casbin | Apache 2.0 | 替代商业 4A（集团已有 4A 时仍需对接） |
| 报表 | 固定报表 **poi-tl / JasperReports**；自助分析 **Superset** | Apache 2.0 / LGPL-3.0 / Apache 2.0 | 替代 FineReport；工作量 +2~4 周 |
| 文档 | **EasyExcel + POI + poi-tl + LibreOffice + PDFBox + ofdrw** | Apache 2.0 / MPL-2.0 | 替代 iText/Aspose |
| 对象存储 | **本地文件系统 + SHA256 清单**（小规模）→ **SeaweedFS** / Ceph | — / Apache 2.0 / LGPL-2.1 | **避开 MinIO**（AGPL + 二进制分发政策变化） |
| 国密 | **Tongsuo + Bouncy Castle + GmSSL**；密钥用 **OpenBao** | Apache 2.0 / BC License / Apache 2.0 / MPL-2.0 | 避开 Vault（BUSL） |
| 审计/安全 | **自研哈希链审计 + OpenSearch + JumpServer + Coraza + Trivy** | Apache 2.0 / GPL-3.0 | 替代商业日志审计一体机 |
| 监控 | **Prometheus + Alertmanager + SkyWalking + Grafana（或 Perses）** | Apache 2.0 / AGPL-3.0 | 一致 |
| 部署 | **阶段一：docker compose / Podman**；生产：**K3s 3 节点 + APISIX + Harbor** | Apache 2.0 | 替代国产 K8s 商业发行版 |
| **仍需付费** | 等保测评、密评、**密码机/云密码服务**、国密证书、短信、信创 OS | — | 这几项**无开源替代** |

---

## 1. 设计原则（在"没钱"的约束下依然要守住的架构纪律）

1. **组件数量上限 8 个**。开源省钱但耗人力；每多一个组件就多一份升级、备份、告警、漏洞响应负担。当前阶段：`应用 + 数据库 + 反向代理 + 备份脚本` 四个就够跑。
2. **能用"表 + 定时任务"解决的，不引入中间件**。Outbox 表替代 MQ、物化视图替代 OLAP 库、本地文件系统替代对象存储。
3. **不锁定单一实现**：数据访问层保留方言层（PG ↔ openGauss），存储层保留 `FileStorage` 接口（本地 ↔ S3 协议），消息层保留 `EventPublisher` 接口（DB 轮询 ↔ RocketMQ）。
4. **开源不等于合规**：信创目录多收商业产品，开源内核需"有商业发行版的同源产品"作为后备论证（见 §8.2）。
5. **许可证先审后用**：任何引入前先看 LICENSE 文件，特别是 AGPL / SSPL / BUSL / GPL（见 §2）。
6. **不可用的开源就是不选**：优先选"近 6 个月有提交、有 2 个以上维护者、有 CVE 响应记录"的项目。

---

## 2. 许可证红线清单（最容易踩的坑）

> 下表是"看起来开源、实际有约束"的组件。定版前以各仓库 `LICENSE` 与官方公告为准，并在架构评审记录中留痕。

| 组件 | 真实许可证 | 风险 | 开源替代 |
|---|---|---|---|
| **Redis ≥ 7.4** | RSALv2 / SSPLv1（非 OSI 认可） | 提供托管服务或分发需商业授权；国企合规审查常被质疑 | **Valkey（BSD-3）**、KeyDB（BSD-3） |
| **MinIO** | AGPL-3.0 + 2025 年起收紧二进制分发 | AGPL 传染性争议；二进制获取渠道变化 | **SeaweedFS（Apache 2.0）**、Ceph RGW（LGPL-2.1）、本地文件系统 |
| **HashiCorp Vault** | BUSL-1.1（非开源） | 生产使用需商业授权 | **OpenBao（MPL-2.0，Linux 基金会分支）** |
| **Grafana / Loki** | AGPL-3.0 | 内部使用一般可接受（未分发、未修改），但部分国企法务要求替换 | **Perses（Apache 2.0）** + OpenSearch（Apache 2.0） |
| **Elasticsearch / Kibana** | SSPL / Elastic License 2.0 | 非 OSI 开源 | **OpenSearch（Apache 2.0）** |
| **XXL-Job** | GPL-3.0 | 独立部署通常不传染，但审查成本高 | **PowerJob（Apache 2.0）**、Spring Batch + K8s CronJob |
| **iText** | AGPL-3.0（商用需授权） | 出单据场景高频踩坑 | **PDFBox（Apache 2.0）**、ofdrw（Apache 2.0） |
| **Camunda 7 社区版** | Apache 2.0（但社区维护已收窄） | 长期断供风险 | **Flowable 7**、Warm-Flow |
| **Docker Desktop** | 商业授权 | 企业环境需付费 | Docker Engine（Apache 2.0）/ Podman（Apache 2.0）/ containerd |
| **Oracle JDK** | 商业（NFTC 之外） | 生产使用需订阅 | **OpenJDK 21**、毕昇 JDK、Dragonwell（GPLv2+CE） |
| **JimuReport 开源版** | Apache 2.0（功能子集） | 大屏/填报等在企业版 | 报表用 poi-tl/JasperReports 自建 |
| **ClamAV / JumpServer / Ansible** | GPL-2.0 / GPL-3.0 / GPL-3.0 | 作为独立服务调用不传染，但需说明边界 | 保留，文档中写明"独立进程、不链接、不分发" |

**结论**：本方案默认组合里**不含任何 AGPL/SSPL/BUSL 组件**（Grafana 作为可选项单列，并给出 Perses 替代）。

---

## 3. 推荐组合总表

| 层 | 组件 | 许可证 | 选它的理由 | 商业替代 | 主要风险 |
|---|---|---|---|---|---|
| 运行时 | OpenJDK 21（或毕昇 JDK） | GPLv2+CE | 免授权、信创 OS 可跑、生态全 | Oracle JDK / 达梦 JDK | 国产 OS 上的 ABI 差异 → 用对应发行版 JDK |
| 框架 | Spring Boot 3.x | Apache 2.0 | 事实标准，社区补丁快 | — | 大版本升级破坏性 → 冻结大版本 |
| 持久层 | MyBatis-Plus | Apache 2.0 | 复杂 SQL 可控，PG/openGauss 方言好写 | jOOQ（商用版） | 动态 SQL 注入 → 强制参数化 + 扫描 |
| 数据库 | openGauss 5.0/6.x LTS | Mulan PSL v2 | 信创友好、PG 协议兼容、国密函数内置 | 达梦 DM8 / 金仓 V9（付费） | 社区运维工具弱 → 自建备份/巡检脚本 |
| 开发库 | PostgreSQL 16/17 | PostgreSQL License | 本地开发零成本；SQL 与 openGauss 高度兼容 | — | 语法差异（`RETURNING`、`ON CONFLICT`、序列）→ 建方言层 + 双库 CI |
| 缓存 | Valkey 8 | BSD-3 | Redis 协议兼容、许可证干净 | Redis（RSALv2）/ Tendis | 生态工具较新 → 用 `redis-cli` 兼容客户端即可 |
| 工作流 | Flowable 7 | Apache 2.0 | BPMN 2.0、可嵌入、会签/驳回完整 | 商业 BPM | 无可视化设计器 → bpmn-js 自建或手写 BPMN |
| 规则编排 | LiteFlow | Apache 2.0 | 校验规则可编排、国产活跃 | Drools（Apache 2.0，重） | 学习曲线 → 仅用于校验链，不滥用 |
| 调度 | PowerJob | Apache 2.0 | 可视化、分片、失败重试 | XXL-Job（GPL-3.0） | 社区规模小于 XXL-Job → 版本锁定 |
| 网关 | APISIX 3.x（或 Traefik MIT） | Apache 2.0 | 限流/鉴权/证书/审计插件全 | Kong（部分商业） | 插件学习成本 → 只用核心插件 |
| 身份 | Keycloak 26.x | Apache 2.0 | OIDC/SAML/LDAP/MFA/会话全 | 商业 4A / MaxKey（国产） | 无"国企 4A"完整语义 → 自研组织/岗位映射 |
| 权限 | Spring Security + Casbin | Apache 2.0 | RBAC×ABAC 策略外置 | 商业权限中台 | 策略膨胀 → 策略即配置，需评审 |
| 国密 | Tongsuo（OpenSSL 国密分支） | Apache 2.0 | 国密 TLS 套件完整 | 商用密码中间件（付费） | 密评要求硬件模块 → §6.3 |
| 国密 SDK | Bouncy Castle | BC License（MIT 类） | Java 侧 SM2/SM3/SM4 完整 | 商用密码 SDK | FIPS/国密认证不在开源侧 → 密评需说明 |
| 密钥管理 | OpenBao | MPL-2.0 | 动态密钥、租期、审计 | Vault（BUSL）/ 密码机 | 社区较新 → 关键密钥仍建议落密码机 |
| 对象存储 | 本地文件系统 → SeaweedFS | — / Apache 2.0 | 免运维起步；S3 协议可平移 | MinIO（AGPL）/ 商用 OSS | 单机无冗余 → 定期异地备份 + SHA256 校验 |
| 全文检索 | OpenSearch 2.x（可选） | Apache 2.0 | 发票/备注检索 | Elastic（SSPL） | 多一个组件 → 量小用 PG `tsvector` |
| 报表（固定） | poi-tl（模板）+ JasperReports（复杂） | Apache 2.0 / LGPL-3.0 | 模板即报表，改版不发版 | FineReport（付费） | 复杂中国式报表工作量大 → 优先模板化 |
| BI（自助） | Apache Superset | Apache 2.0 | 自助取数、权限行级 | 帆软 BI（付费） | 部署较重 → 可选，初期不做 |
| 文档 | EasyExcel + POI + PDFBox + ofdrw + LibreOffice | Apache 2.0 / MPL-2.0 | 出单、转版式、OFD 归档全免费 | Aspose / iText | LibreOffice 版式漂移 → 逐格比对回归 |
| 日志 | OpenSearch + Dashboards | Apache 2.0 | 集中检索、留存策略 | 商业日志审计一体机 | 存储成本 → 冷热分层 + 定期归档 |
| 监控 | Prometheus + Alertmanager | Apache 2.0 | 标准 | — | 长期存储 → VictoriaMetrics（Apache 2.0） |
| 可视化 | Grafana（AGPL）或 Perses（Apache 2.0） | AGPL-3.0 / Apache 2.0 | 看板丰富 / 许可干净 | 商业监控 | AGPL 合规 → 默认给 Perses 方案 |
| APM | SkyWalking | Apache 2.0 | 链路 + 慢 SQL + 拓扑 | 商业 APM | 采样调优 → 按接口分级采样 |
| 堡垒机 | JumpServer 社区版 | GPL-3.0 | 等保"运维审计"必备 | 商业堡垒机 | GPL 边界 → 独立部署、不二次开发分发 |
| 主机安全 | Wazuh | GPL-2.0 | HIDS + 文件完整性 + 合规基线 | 商业 HIDS | 资源占用 → Agent 限流 |
| 漏扫 | Trivy + OWASP Dependency-Check + SonarQube Community | Apache 2.0 / LGPL-3.0 | CI 门禁可自动化 | 商业漏扫 | 误报 → 建基线白名单并定期复核 |
| WAF | Coraza + OWASP CRS | Apache 2.0 | 开源 WAF，规则成熟 | 商业 WAF | 误拦截 → 观察模式先行 |
| 杀毒 | ClamAV（独立服务） | GPL-2.0 | 上传文件扫描，等保要求 | 商业杀毒引擎 | 大文件性能 → 异步扫描 + 大小上限 |
| 容器 | K3s / KubeKey + KubeSphere | Apache 2.0 | 轻量、国产社区活跃 | 国产 K8s 商业发行版 | 单控制面 → 3 节点 etcd |
| 镜像仓库 | Harbor | Apache 2.0 | 签名、扫描、复制 | 商业 registry | 需独立存储 → 与业务盘分离 |
| CI | Gitea + Woodpecker（或 GitLab CE） | MIT / Apache 2.0 | 轻量、自托管 | GitLab 商业版 | 生态弱 → 复杂流水线用 Jenkins（MIT） |
| 备份 | pg_basebackup / gs_basebackup + restic | PostgreSQL License / BSD-2 | 免费、可脚本化 | 商业备份软件 | 恢复演练缺失 → 季度演练写入运维规程 |

---

## 4. 分领域说明

### 4.1 数据库：openGauss 为主、PostgreSQL 为开发基线

| 方案 | 许可证 | 适合 | 不适合 |
|---|---|---|---|
| **openGauss 5.0/6.x LTS** | Mulan PSL v2 | 生产（信创要求、国密函数、审计日志） | 需要大量 PG 扩展（`pg_cron`、`pg_partman` 等插件生态弱） |
| **PostgreSQL 16/17** | PostgreSQL License | 开发/测试、演示、单机部署 | 严格"信创目录"评审（需说明） |
| 达梦 DM8 / 金仓 V9 | 商业 | 已采购或客户强制要求 | 无预算场景 |

**关键做法（避免"开发用 PG、上线换 openGauss"的返工）**：

1. 建 `dialect` 层：分页、`UPSERT`、序列、`JSON` 取值、批量插入统一封装；业务代码禁止直写方言 SQL。
2. CI 双跑：同一套集成测试在 PG 与 openGauss 上各跑一遍（openGauss 用容器或单机实例）。
3. 避开 openGauss 不支持的 PG 特性：`ON CONFLICT DO UPDATE` 的复杂形式、部分窗口函数、`pg_*` 系统函数。用"先查后写 + 唯一约束兜底"替代。
4. 备份：`gs_basebackup` + WAL 归档；**每季度做一次恢复演练**（等保要求"备份恢复"有记录）。

**风险**：openGauss 社区版企业级工具（监控、巡检、迁移）弱于商业发行版；若未来进入信创采购流程，可平滑替换为"海量/云和恩墨/中软"的 openGauss 商业发行版（同源，代码零改动），这是选它而不是选纯 PG 的核心理由。

### 4.2 后端：全部为 Apache 2.0，无授权风险

| 组件 | 许可证 | 说明 |
|---|---|---|
| Spring Boot 3.x / Framework 6.x | Apache 2.0 | 社区版长期免费；商业支持可选不必须 |
| Spring Security / Spring Batch | Apache 2.0 | 认证授权与批处理 |
| MyBatis-Plus | Apache 2.0 | 注意：`mybatis-plus-generator` 等模块同为 Apache 2.0 |
| Flowable 7 | Apache 2.0 | 引擎免费；**Flowable Design/Work（可视化设计器、表单设计器）为商业版** → 用 bpmn-js（MIT）自建建模页，或直接维护 BPMN XML |
| LiteFlow | Apache 2.0 | 校验规则编排 |
| PowerJob | Apache 2.0 | 调度（替代 GPL 的 XXL-Job） |
| Hutool / MapStruct / Lombok | Mulan PSL v2 / Apache 2.0 / MIT | 工具库（Lombok 注意 JDK 版本兼容） |

**为什么坚持 Java 而不是回到 Node**（在开源语境下依然成立）：国产库 JDBC 驱动、Flowable 引擎、Spring Batch、信创中间件适配都只在 Java 侧完整；Node 方案在 openGauss 驱动与事务批处理上会额外自研。

### 4.3 前端：全部 MIT/Apache，零成本

Vue 3（MIT）、Vite（MIT）、TypeScript（Apache 2.0）、Element Plus（MIT）、Pinia（MIT）、Axios（MIT）、ECharts（Apache 2.0）、vxe-table（MIT，大表格）、bpmn-js（MIT，流程建模）、dayjs（MIT）。

**后台管理壳：自建，不引入若依/低代码平台**（决策依据见 [ruoyi-fit-assessment.md](./ruoyi-fit-assessment.md)）。前端以开源中后台模板为起点二次开发，只保留布局、主题、基础组件，剥离演示页面与模板自带的权限实现：

| 模板 | 许可证 | 选它的理由 | 需剥离的部分 |
|---|---|---|---|
| **vue-pure-admin** | MIT | 结构清晰、体积可控、TS 完整 | 演示页、mock、示例权限 |
| **vue-element-plus-admin** | MIT | 与 Element Plus 贴合度高、表单/表格封装好 | 演示模块、示例路由 |
| Vben Admin | MIT | 生态大、插件多 | 体量偏大，需裁剪 |
| SoybeanAdmin | MIT | 主题与工程化现代 | 与 Element Plus 生态略有差异 |

> 模板许可证以各仓库 `LICENSE` 为准（评估时均为 MIT），落地前复核。

**壳的边界**（对应 ruoyi 评估文首"自建范围"6 项）：登录（含 TOTP 双因子）、用户/角色/菜单（前端动态路由由后端菜单树生成、按钮级权限码）、字典（`useDict`）、文件上传（`FileStorage` 接口 + SHA256 + 病毒扫描）、Excel 导出（流式 + 异步任务 + 水印 + 留痕）、审计表（哈希链 + 归档）。数据权限用 `sys_role_scope`（主体/部门/渠道/商社四维）+ 查询拦截器，**不做 SQL 字符串拼接**。

**取舍**：放弃商业低代码/报表设计器，改为"模板 + 配置"驱动：结算单模板、发放模版、校验规则、审批流程都以文件/配置存在版本库中，改配置不发版。这比买低代码平台便宜，但要求业务方接受"模板文件"这种交付形态。

### 4.4 工作流：引擎开源、设计器自建（或不要引擎）

| 方案 | 成本 | 适合 |
|---|---|---|
| **Flowable 7 + bpmn-js 建模页** | 0 元 + 约 1~2 周开发 | 多审批场景（成果/合同、结算单、异常核销、费率变更） |
| **Warm-Flow（Apache 2.0，国产）** | 0 元 + 约 3~5 天 | 简单串行/并行审批，表结构轻 |
| **自研状态机 + 审批表** | 0 元 + 3 天 | 审批节点 ≤ 5 且几乎不变 |

**建议**：先用「自研状态机 + 审批表」跑通成果/合同审批（阶段 4 之前），确有复杂流程（会签、加签、动态分支）再引入 Flowable。**不要为了"看起来专业"提前上 BPMN**——引擎表膨胀、设计器自建、表单版本化都是真实成本。

### 4.5 身份权限：Keycloak 替代 4A 的 70%

| 能力 | Keycloak（Apache 2.0） | 商业 4A | 差距与补齐 |
|---|---|---|---|
| OIDC / SAML / LDAP 联邦 | ✅ | ✅ | — |
| MFA（TOTP） | ✅ 内置 | ✅ | 短信/CA 需外接（短信付费，CA 证书付费） |
| 用户/组/角色 | ✅ | ✅ | 国企"组织-岗位-人员-应用"四层语义需自建映射表 |
| 账号全生命周期（入职/调岗/离职） | ⚠️ 需对接 HR 或自研流程 | ✅ | 自研"账号申请-审批-开通"流程（复用 §4.4） |
| 集中审计报表 | ⚠️ 事件日志可导出 | ✅ 内置合规报表 | 自研审计视图（我们本来就要做 §7 审计） |
| 单点登出、会话管控 | ✅ | ✅ | — |

**结论**：Keycloak 能覆盖认证与授权主干；差额部分是"国企 4A 语义 + 合规报表"，用自研薄层补齐。若未来集团统一 4A，Keycloak 可降级为"broker"（联邦到集团 IdP），不废弃。

**数据权限**：功能权限用 Spring Security 的 `@PreAuthorize`；数据权限用 Casbin 策略 + 查询拦截器强制注入 `dept / service_entity_code / merchant` 范围；敏感列（身份证、卡号、金额）在 MyBatis 拦截器层做脱敏与加密（SM4）。

### 4.6 国密：软件栈能覆盖 80%，剩下 20% 必须花钱

| 环节 | 开源方案 | 许可证 | 能否满足密评 |
|---|---|---|---|
| 传输加密（国密 TLS） | **Tongsuo**（OpenSSL 国密分支）或 GmSSL | Apache 2.0 | ✅ 协议层可满足 |
| 应用加密（SM2/SM3/SM4） | **Bouncy Castle**（Java）、GmSSL（C） | BC License / Apache 2.0 | ✅ 算法正确性可满足 |
| 密钥管理 | **OpenBao** + 定期轮换 | MPL-2.0 | ⚠️ 软件密钥模块多为**一级**，三级系统通常要求**二级及以上** |
| 密码模块（硬件） | 无开源替代 | — | ❌ **必须采购**：服务器密码机 / 签名验签服务器 / 云密码服务 |
| 国密证书 | 自建 CA（Tongsuo 签发）可用于内网测试 | — | ⚠️ 生产/对外一般需第三方 CA 签发（付费） |
| 电子签章 | 自研 + PDFBox/ofdrw 盖章 + 时间戳 | Apache 2.0 | ⚠️ 可靠电子签名需 CA 证书与可信时间戳（付费） |

**这是本方案唯一"开源无法闭合"的合规缺口**，必须提前向决策者说明：密评不是"装个库"能过的，密码模块是硬件资质问题。**省钱路径**：用云密码服务（按年订阅，通常万元级/年）替代自购密码机，避免一次性硬件投入与机房托管。

### 4.7 审计与安全：等保三级能靠开源满足的部分

| 等保控制项 | 开源实现 | 缺口 |
|---|---|---|
| 安全审计（日志 ≥6 个月、防删改） | 自研 `audit_log`（哈希链）+ OpenSearch 集中存储 + 只读归档 | 第三方独立审计系统（一体机）通常为商业产品 → 用"审计库独立部署 + WORM 介质 + 双人权限"作为补偿措施，并在测评中说明 |
| 运维审计（堡垒机） | JumpServer 社区版（GPL-3.0） | 商业堡垒机有更强录像与审批 → 社区版够用 |
| 入侵防范 | Wazuh（HIDS）+ Coraza/CRS（WAF）+ 主机防火墙 | 商业态势感知 → 非必需 |
| 恶意代码防范 | ClamAV 独立服务 | 商业引擎检出率更高 → 可接受 |
| 漏洞管理 | Trivy + Dependency-Check + SonarQube CE + 月度升级窗口 | 商业漏扫服务 → 可自测 + 年度第三方渗透（付费可选） |
| 数据库审计 | openGauss 审计日志 + pgaudit（PG） + 集中采集 | **开源短板**：无专业数据库审计产品 → 用"应用层全量 SQL 审计 + 账号最小权限 + 双人运维"补偿 |
| 数据完整性 | 记录级 SHA256 + 审计链哈希 + 每日摘要落 WORM | — |
| 个人信息保护 | SM4 列级加密 + 脱敏 + 查看留痕 + 导出水印 | — |

**审计链实现要点（零成本）**：

```
audit_log(id, at, actor, action, object_type, object_id, before, after,
          prev_hash, row_hash)          -- row_hash = SHA256(prev_hash || 本行规范化字段)
每日 23:59 生成当日摘要 → 写入只追加文件/WORM 介质 → 摘要再入次日链
```

### 4.8 监控：Prometheus 系全开源，可视化注意许可证

| 能力 | 选型 | 许可证 | 备注 |
|---|---|---|---|
| 指标采集 | Prometheus + exporters | Apache 2.0 | 长期存储用 VictoriaMetrics（Apache 2.0） |
| 告警 | Alertmanager + 企业微信/钉钉 Webhook | Apache 2.0 | 短信告警付费（可选） |
| 链路追踪 | SkyWalking | Apache 2.0 | OAP + UI 一体，无需 ES（可用内置存储或 OpenSearch） |
| 日志 | OpenSearch + Dashboards | Apache 2.0 | 按天索引 + ILM 冷热分层 |
| 看板 | **Perses（Apache 2.0）** 或 Grafana（AGPL-3.0） | — | 合规从严选 Perses；内部使用 Grafana 通常可接受 |
| 可用性 | Uptime Kuma | MIT | 拨测与证书到期提醒 |
| 业务监控 | 自研指标表 + 定时聚合 + 看板 | — | **本系统最关键**：批次滞留时长、导入失败率、对账差异率/金额、未归集发票数 |

**业务监控示例（必须做，不必花钱）**：

```sql
-- 每个状态滞留超 7 天的批次数
SELECT status, COUNT(*) FROM batch
WHERE status NOT IN ('reconciled','archived')
  AND updated_at < now() - interval '7 day'
GROUP BY status;
```

### 4.9 部署：现在别上 K8s

| 阶段 | 方案 | 组件数 | 说明 |
|---|---|---|---|
| 当前（无预算、1~2 人） | **docker compose / Podman + systemd + Nginx/Caddy** | 4 | 应用、数据库、反向代理、备份定时器 |
| 上线前（等保测评） | **K3s 3 节点**（或 KubeKey+KubeSphere）+ APISIX + Harbor | 8 | 高可用、滚动发布、镜像扫描 |
| 集团化 | 国产 K8s 发行版 / 集团云 | — | 回到 [tech-stack-proposal.md](./tech-stack-proposal.md) |

**取舍**：容器化在等保测评中可行，但测评会关注"容器逃逸、镜像来源、编排面暴露"。K3s 单集群够用；**不建议**为了"云原生"上 Service Mesh（Istio 组件多、资源占用大、运维门槛高，收益在本场景接近零）。

### 4.10 报表与文档：开源替代商业的核心是"模板化"

| 场景 | 开源做法 | 工作量 | 商业替代 |
|---|---|---|---|
| 平台发放模版（克隆原版式） | POI 克隆底版 + 单元格填充（保留说明区） | 已有成熟路径 | — |
| 服务结算单 / 成果验收单 | **poi-tl**（Word/Excel 模板 + 标签填充）→ PDFBox 转 PDF → ofdrw 转 OFD | 3~5 天/模板 | Aspose / FineReport |
| 中国式复杂报表（多层表头、分组小计） | JasperReports（LGPL-3.0）+ Jaspersoft Studio 设计 | 5~10 天/张 | FineReport |
| 自助取数 | Superset（Apache 2.0），数据源为 PG/openGauss 只读副本 | 3 天 | 帆软 BI |
| 批量导出 | EasyExcel 流式 + 异步任务 + ZIP 分卷 | 2 天 | — |
| 发票版式 | 数电票原生 OFD/XML 直接归档，不二次转换 | 0 | — |

**许可证说明**：JasperReports Library 为 **LGPL-3.0**，以 jar 依赖方式使用、不修改其源码即可商用（动态链接）。若法务不接受 LGPL，则只用 poi-tl + PDFBox（全 Apache 2.0）。

---

## 5. 轻量化部署基线（可直接照做）

### 5.1 档位 A：单机（现在就能跑）

```
┌──────────────────────────────────────────────────────────┐
│ 1 台 4C8G（或开发机）                                     │
│                                                          │
│  Caddy/Nginx  ──TLS(国密可选)──  应用(Spring Boot, 8080) │
│       │                              │                   │
│       └──── /files (静态与原件)       ├── openGauss/PG   │
│                                      ├── Valkey (可选)   │
│                                      └── 本地目录 /data   │
│                                                          │
│  定时器：备份(restic) / 审计摘要 / 业务指标聚合 / 健康检查 │
└──────────────────────────────────────────────────────────┘
```

- 组件 4 个：Caddy/Nginx、应用、数据库、（可选）Valkey；
- 备份：`pg_dump/gs_dump` 每日 + `restic` 增量到异地（NAS/对象存储）；
- 安全：防火墙仅开 443，SSH 仅跳板 IP，数据库只监听 localhost；
- 密钥：`.env`（0600 权限）+ 启动注入；后续迁 OpenBao 或密码机。

### 5.2 档位 B：标准生产（等保测评前）

```
        WAF(Coraza) ── APISIX ── 应用 ×2
                         │
        ┌────────────────┼──────────────────┐
        ▼                ▼                  ▼
   openGauss 主备    Valkey（可选）    SeaweedFS/文件系统
        │
   OpenSearch(日志)  Prometheus+Grafana/Perses  SkyWalking  JumpServer
        │
   restic 异地备份 + 审计摘要 WORM
```

- 组件 8~10 个，全部开源；
- 部署方式：K3s 3 节点（或 3 台虚机 + systemd，视运维能力）；
- 与档位 A 的差异仅在"高可用与集中审计"，应用代码零改动。

---

## 6. 仍需付费的环节（无法用开源绕过）

| # | 项目 | 是否强制 | 参考量级 | 说明与省钱路径 |
|---|---|---|---|---|
| 1 | **等保三级测评** | 强制（定级备案后） | 3~8 万/次，1~2 年一测 | 测评机构收费；备案本身免费但需材料与整改 |
| 2 | **密评（商用密码应用安全性评估）** | 强制（三级系统） | 3~8 万/次 | 与等保同期；整改可能要求补硬件 |
| 3 | **密码模块（密码机/签名验签服务器/云密码服务）** | 密评实质要求 | 硬件 3~15 万一次性；云密码服务 1~3 万/年 | **优先云密码服务**，避免硬件与机房投入 |
| 4 | 国密 SSL 证书（对外服务） | 视部署 | 数千~1 万/年 | 内网可用自建 CA（Tongsuo 签发），对外建议第三方 CA |
| 5 | CA 证书 / USBKey（电子签章） | 按需 | 数百~数千/个/年 | 仅关键单据签章需要 |
| 6 | 短信通道（双因子/通知） | 可规避 | 0.03~0.05 元/条 | 用 TOTP（Keycloak 内置）替代大部分场景 |
| 7 | 信创 OS / 服务器 / 云资源 | 视采购 | 按机器/按年 | 麒麟/UOS 商业授权；开源 OS（龙蜥/OpenEuler）可过渡 |
| 8 | 商业维保（可选） | 非强制 | 按年（通常 15%~25% 软件价） | openGauss 商业发行版、K8s 支持；无 SLA 要求可暂不买 |
| 9 | 第三方渗透测试（可选） | 非强制 | 1~3 万/次 | 可自测（Trivy/DAST）替代，监管检查时再补 |
| 10 | 人力（隐性成本） | — | 显著 | 开源省授权费但需自建运维、报表、堡垒机；**这是最大成本项** |

**给决策者的一句话**：软硬件授权可以从几十万降到接近零，但**测评与小计 6~16 万/周期**降不下来；人力投入会上升。若连测评预算都没有，则系统只能停留在"内部试用"，无法作为正式生产系统对外承载结算业务。

---

## 7. 取舍与风险（Top 10）

| # | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| 1 | openGauss 与 PG 语法差异导致返工 | 高 | 中 | 开发即用方言层 + 双库 CI；不依赖 PG 专有扩展 |
| 2 | 开源产品不在信创目录，采购/审计不认 | 中 | 高 | 选"有商业同源发行版"的内核（openGauss、K8s），需要时买发行版完成合规 |
| 3 | 密评要求硬件密码模块，预算缺位 | 高 | 高 | 云密码服务（年付）+ 提前与测评机构确认口径 |
| 4 | 报表工作量被低估（替代 FineReport） | 高 | 中 | 优先 poi-tl 模板；复杂报表先用 Excel 导出过渡 |
| 5 | Flowable 无免费设计器，流程维护困难 | 中 | 中 | 极简场景用自研状态机；复杂场景 bpmn-js 自建 |
| 6 | 关键开源组件断供（如 Camunda 社区版收窄） | 中 | 中 | 锁定版本 + 保留替换路径（Flowable ↔ Warm-Flow） |
| 7 | AGPL 组件引发合规争议（Grafana/MinIO） | 中 | 中 | 默认用 Perses/SeaweedFS；Grafana 仅内部可选 |
| 8 | 组件过多导致单人运维过载 | 高 | 高 | 组件数上限 8；档位 A 只用 4 个；宁缺勿滥 |
| 9 | 开源安全补丁响应滞后 | 中 | 高 | 订阅 GitHub Advisory；月度升级窗口；Trivy 门禁 |
| 10 | 备份恢复了才发现不可用 | 中 | 高 | 季度恢复演练写入运维规程（等保也要看记录） |

---

## 8. 与等保三级 / 信创的对照

### 8.1 等保三级：开源能否满足

| 控制类 | 开源满足度 | 需补充的动作 | 需付费 |
|---|---|---|---|
| 安全物理环境 | — | 机房/云资质（不是我方能控） | 云资源 |
| 安全通信网络 | ✅ 国密 TLS（Tongsuo） | 证书、区域划分 | 证书（可选） |
| 安全区域边界 | ✅ APISIX + Coraza + 防火墙 | 访问控制策略文档 | — |
| 安全计算环境 | ✅ 双因子（Keycloak TOTP）+ RBAC×ABAC + 加密 | 基线加固、补丁管理 | — |
| 安全管理中心 | ⚠️ 集中日志（OpenSearch）+ 集中管控 | 等保要求"集中管控"需成体系文档 | — |
| 安全管理制度/机构/人员/建设/运维 | — | **文档与流程工作**（最容易被低估） | 人力 |
| 密码应用（密评） | ⚠️ 软件栈 80% | 密码模块、密钥管理制度 | **硬件/云密码服务** |
| 数据备份恢复 | ✅ pg/gs_basebackup + restic | 恢复演练记录 | — |
| 个人信息保护 | ✅ SM4 加密 + 脱敏 + 留痕 | 告知同意记录、权限矩阵 | — |

### 8.2 信创：开源与目录的现实冲突

- 多数省份信创目录收录的是**商业产品**（达梦、金仓、麒麟、东方通…），**纯开源项目通常无法直接进目录**。
- 务实做法：选"**有商业发行版的同源开源内核**"，让"今天开源跑、明天换发行版合规"成为同一条代码路径：
  - openGauss（社区版）→ 海量 / 云和恩墨 / 中软 openGauss 商业发行版
  - Kubernetes → 华为 CCE / 浪潮云溪 / KubeSphere 企业版
  - K8s 之上的 APISIX → Apache APISIX 商业版（支流科技）
- 硬件层（鲲鹏/飞腾/麒麟/UOS）**通常必须采购**，这是信创的硬性部分，与开源无关。

---

## 9. 与业务流程、数据模型的衔接（不变项）

| 不变项 | 说明 |
|---|---|
| 工序 A–G | 明细清洗 → 测算 → 模版 → 入机 → 单据 → 发票 → 对账，映射到 `settlement / disbursement / document / invoice / recon` 模块，与 [system-integration-design.md](./system-integration-design.md) §3 一致 |
| 数据模型 | `merchant`（商社=客户企业）、`platform` + `platform_rate`、`batch`/`batch_item`/`batch_event`、`invoice`/`invoice_link`、`recon`/`recon_exception`、`audit_log` 全部保留 |
| 算费红线 | 只允许 `CallableStatement` 调 `EXEC UpdateLHYGData_new`；`platform_rate` 仅做预估与对账核对 |
| 公司库只读 | `LegacySqlServerAdapter` 只暴露 `query*` 与 `execProcedure`；ArchUnit 规则禁止写方法 |
| 批次状态机 | 服务端事实驱动；开源栈下用 DB 事务 + 唯一约束保证，不依赖分布式锁 |

**技术映射变化**（相对商业版）：`SQLite→Postgres` 变为 `openGauss(生产)/PG(开发)`；`Flowable + 商业设计器` 变为 `Flowable 引擎 + bpmn-js 或自研状态机`；`4A + 双因子` 变为 `Keycloak + TOTP`；`FineReport` 变为 `poi-tl/JasperReports`；`商业 OSS` 变为 `本地文件系统/SeaweedFS`；`国产 K8s` 变为 `K3s`。

---

## 10. 升级路径（有预算后按此替换）

| 优先级 | 替换项 | 从 | 到 | 触发条件 |
|---|---|---|---|---|
| P0 | 密码模块 | 云密码服务 | 自建密码机 + 签名验签服务器 | 密评整改要求、或年费高于硬件折旧 |
| P1 | 数据库 | openGauss 社区版 | openGauss 商业发行版 / 达梦 | 进入信创采购流程、需 7×24 支持 |
| P2 | 报表 | poi-tl + JasperReports | FineReport | 报表需求 > 30 张或业务方自助要求强 |
| P3 | 身份 | Keycloak | 集团 4A | 集团统一身份建设完成 |
| P4 | 部署 | K3s | 国产 K8s 商业发行版 | 多系统统一运维、等保要求集中管控 |
| P5 | 监控可视化 | Perses | Grafana 企业版 / 商业 APM | 运维团队成型 |

**替换成本控制**：上述每一项都在本方案中预留了接口边界（存储、消息、身份、报表引擎），替换时只改适配层，不动业务逻辑。

---

## 附录 A：开源组件许可证速查

| 许可证 | 商用 | 修改后分发 | 传染性 | 本方案组件 |
|---|---|---|---|---|
| Apache 2.0 | ✅ | 需保留声明 | 无 | Spring Boot、Flowable、MyBatis-Plus、APISIX、SkyWalking、Prometheus、K8s、Tongsuo、PDFBox、poi-tl、EasyExcel、JasperReports 之外多数 |
| MIT | ✅ | 需保留声明 | 无 | Vue、Vite、Element Plus、bpmn-js、Uptime Kuma、Gitea |
| BSD-3 | ✅ | 需保留声明 | 无 | Valkey、restic(BSD-2) |
| Mulan PSL v2 | ✅ | 需保留声明 | 无 | openGauss、Hutool |
| PostgreSQL License | ✅ | 需保留声明 | 无 | PostgreSQL |
| MPL-2.0 | ✅ | 修改文件需开源 | 文件级 | OpenBao、LibreOffice |
| LGPL-3.0 | ✅（动态链接） | 修改库需开源 | 库级 | JasperReports、SonarQube CE |
| GPL-2.0/3.0 | ✅（独立进程） | 分发需开源 | 进程级（存争议） | ClamAV、JumpServer、Wazuh、Ansible |
| AGPL-3.0 | ⚠️（网络服务也触发） | 需开源 | 强 | Grafana、Loki（默认替换为 Perses/OpenSearch） |
| SSPL / BUSL / RSALv2 | ❌ 需商业授权 | — | — | Redis≥7.4、MinIO、Vault、Elastic（均已替换） |

> 说明：GPL/AGPL 的"传染范围"在法务上有解释空间，本方案的处理原则是——**能替换就替换，不能替换就独立进程 + 不修改 + 不分发**，并在架构文档中写明边界，供合规审查引用。

## 附录 B：术语

| 术语 | 含义 |
|---|---|
| 密评 | 商用密码应用安全性评估（GM/T 0054），三级系统强制 |
| 密码模块等级 | GB/T 37092 定义的一至三级，密评通常要求二级及以上（软件模块多为一级） |
| WORM | 一次写入多次读取，用于审计与档案防篡改 |
| Outbox | 本地事务写"待发事件表"，定时投递，替代 MQ 保证最终一致 |
| 方言层 | 隔离 PG/openGauss 语法差异的 SQL 封装层 |
| 组件数上限 | 本方案的运维纪律：生产环境同时运行的中间件不超过 8 个 |
