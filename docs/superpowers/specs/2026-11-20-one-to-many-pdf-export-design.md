# 一对多拆票：PDF 打包漏下载修复与回填明细表设计

日期：2026-11-20
状态：已评审通过，进入实现

## 1. 问题与根因

用户反馈：模板匹配中「一对多」（一行支出由多张发票合并开具）的记录，在勾选「同时打包发票 PDF」时，这些发票的 PDF 没有进 zip。

根因是字段断链，不是概率性漏文件：

| 环节 | 位置 | 现状 |
|---|---|---|
| 匹配层 | `matching.py:545-551` | `one_to_many` 只返回 `invoice_ids`（数组），没有 `invoice_id`；`one_to_one` / `many_to_one` 返回单数 `invoice_id` |
| 前端 | `web/index.js:520`、`634` | 默认勾选与手动勾选都只写 `m.invoice_id`，一对多行为 `undefined` |
| 请求 | `web/index.js:679` | `JSON.stringify` 丢弃 `undefined` 字段，请求体里没有这一行的 ID |
| 后端 | `web/app.py:859-863` | 收集不到 `invoice_id` 就跳过；全是一对多行时直接返回「无可打包的发票」 |

全库检索 `invoice_ids`：仅在 `matching.py:549` 产生，零个下游消费者。因此一对一、多对一正常，仅一对多整行 PDF 全丢。

附带缺陷：一对多的多个发票号用换行符拼成一个字符串（`matching.py:544`），把数据降级成文本，下游每次都要重新解析字符串；行高、筛选、csv 清单都受影响。

验证样本 `202611身边云发票总表.xlsx` 为待回填模板：Sheet1 有 66 行数据，A~E 有值，F 发票号码 / G 批次 / H 备注 66 行全空，没有发票号、PDF 文件名或路径。它能说明业务存在同键多行（4 组，行 24/25、37/38、42/47、64/65），但**不能用于比对打包结果**；本次结论以代码链路为准。

## 2. 目标与非目标

目标：
1. 一对多行的**每一张**发票 PDF 都进 zip，一对一 / 多对一行为不变。
2. 回填 xlsx 主表结构零改动，多张发票号可读；新增独立「发票明细」sheet，一张发票一行，作为下游唯一权威数据。
3. zip 清单与 PDF 文件名可关联回主表清单行号。
4. 出包前做金额自检，不一致直接失败，不静默产出错误结果。

非目标：
- 不重构匹配算法（子集和、打分、时间预算保持现状）。
- 不改动 MPA 前端架构、不引入框架。
- 不做下游报销 / 税务系统对接。
- 不修改用户原始 xlsx 文件（产出始终是新的回填副本）。

## 3. 数据契约

### 3.1 `confirmed_matched`（前端 → 后端）

每项统一携带发票 ID 数组，消除单复数分裂：

```json
{
  "row_idx": 24,
  "invoice_no": "号A\n号B",
  "invoice_ids": [101, 102],
  "amount": 153270.70,
  "match_type": "one_to_many"
}
```

- `invoice_ids` 对所有匹配类型都是数组；一对一 / 多对一包成单元素数组。
- 保留 `invoice_id` 单值仅作旧版兼容；后端优先取 `invoice_ids`。
- `amount` 为该清单行的支出金额，用于自检；缺省时跳过该行校验。

### 3.2 匹配结果（`matching.py` → 前端）

`one_to_many` 结果按发票号升序排序后再生成 `invoice_no` 与 `invoice_ids`，保证同一次匹配结果可复现、两个字段顺序一致。其余匹配类型结构不变。

### 3.3 「发票明细」sheet

一张发票一行，字段固定：

`清单行号 / 发票号码 / 发票金额 / 开票日期 / 销售方 / 买方主体 / 所属公司 / 邮箱 / 匹配类型 / PDF文件`

- `清单行号` 关联回主表行，可筛选、可 SUM、可直接对账。
- 表名冲突时自动追加序号，不覆盖原模板中已有 sheet。
- 首行冻结、加自动筛选；金额列保留两位小数。

### 3.4 zip 内清单与「发票明细」的 PDF 路径

在原有 12 列前插入「清单行号」，共 13 列；原为常空的「PDF文件」列填入实际 arcname，使清单与 zip 内文件一一对应。磁盘上找不到 PDF 时填「（PDF文件缺失）」，不留空、也不留一个永远找不到的假文件名。

PDF 文件名前缀改为 `r<清单行号>_<全局序号>_<发票号>_<买方>`，例如 `r24_07_2441...pdf`，避免同键多行同名覆盖。

**打包导出**：先 `_build_export_zip(..., arcname_by_id_out=arcname)`，再 `build_detail_rows(..., arcname_by_id=arcname)`，最后生成 xlsx。顺序不能反——明细表若在打包前生成就拿不到 arcname，只能回退成库内文件名，与包内已改名的 PDF 对不上（这正是 2026-11-20 截图里「link1 连不上文件」的根因）。明细表「PDF文件」列填 `pdfs/...` 形式的 zip 内相对路径，**纯文本对账标注，不是超链接**。

**只回填导出**（不打包）：明细表填库内相对路径 `data/pdfs/<邮箱>/xxx.pdf`，列头改为「PDF文件（库内路径·未打包）」，明确告知这份 xlsx 没有附带 PDF。

`xxx_link1.pdf` 里的 `link` 是抓取时 `source_type='link'`（邮件正文链接下载的 PDF）的命名，不是超链接；原始下载 URL 未入库，下载后即丢弃。

## 4. 改动清单

| 文件 | 改动 |
|---|---|
| `matching.py` | `match_one_to_many` 结果排序；`generate_filled_xlsx` 支持 `detail_rows`、换行规范化、行高自适应；新增 `normalize_confirmed` / `build_detail_rows` / `validate_detail_rows` 三个纯函数 |
| `web/index.js` | 统一 `invoice_ids` 数组；`matchedSelected` 带 `amount` / `match_type`；表格内多号用 `<br>` 分行显示 |
| `web/app.py` | 两个导出端点改为调用 `normalize_confirmed`，取 DB 行组装明细并做自检；`_build_export_zip` 增加 `row_idx_by_id` 与 `arcname_by_id_out`，清单与 PDF 命名带清单行号；打包端点先打 zip 再建明细，只回填端点标「未打包」 |
| `tests/test_matching.py` | 新增一对多 ID 展开、明细表生成、金额自检的正反用例 |

`normalize_confirmed` / `build_detail_rows` / `validate_detail_rows` 放在 `matching.py` 且保持无 DB 依赖，便于离线单测；`web/app.py` 只负责取 DB 数据与编排。

## 5. 数据流

```
匹配结果 matched[]
  → 前端 matchedSelected（row_idx → invoice_ids[]）
  → confirmed_matched
  → normalize_confirmed → ids[] + row_idx_by_id
  → db.get_invoices_by_ids(ids)
  → build_detail_rows → 明细行（一票一行）
  → validate_detail_rows（金额自检，失败即中止）
  ├→ generate_filled_xlsx → 主表回填 + 「发票明细」sheet
  └→ _build_export_zip → PDF + 清单.csv/md/xlsx（均带清单行号）
```

日期范围过滤开启时，`ids`、`row_idx_by_id`、明细行三者必须一起裁剪，保持三方一致；此时金额自检跳过（过滤会按设计排除部分发票），并在任务消息中提示。

## 6. 自检规则

按清单行分组，对该行的发票金额求和，与 `amount` 比较（`round(x, 2)`）：

- `one_to_one` / `one_to_many`：`SUM(该行发票金额) == 该行支出金额`，不一致即为错误。
- `many_to_one`：**跳过**。它是一张发票对应多个清单行，按行比较必然不等，属正常业务。
- 任一 `amount` 缺失：跳过该行校验。

错误以 `{"ok": false, "msg": "..."}` 返回前端，不生成文件。

## 7. 兼容性与风险

- 旧前端只传 `invoice_id` 时，后端回退兼容，行为与修复前一致。
- 「发票明细」sheet 只在有 `invoice_ids` 且能取到 DB 行时生成；纯回填、无 ID 的旧路径仍只产出主表。
- `db.get_invoices_by_ids` 按 `id` 升序返回，明细与清单顺序稳定。
- 风险：同一发票被多个清单行引用时，`row_idx_by_id` 取首次出现的行号。匹配算法本身有 `used_invoice_ids` 排他，正常不会发生；若发生，以清单行号较小的为准，不额外报错。

## 8. 验收标准

1. 构造一行支出 = 两张发票金额合计，勾选后打包：zip 内含 2 个 PDF，清单 2 行且都指向同一清单行号，回填 xlsx 的「发票明细」有 2 行。
2. 一对一、多对一场景打包张数与修复前一致。
3. 金额不等时导出返回明确错误，不产出 zip。
4. 现有测试套件全部通过。
