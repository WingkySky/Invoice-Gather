# 发票台账筛选触发与选中状态修复设计

日期：2026-11-30
状态：设计已确认，待用户复核文档

## 1. 问题与根因

用户反馈两个问题：搜索框一输入就自动筛选；日期筛出 8 张并勾选后，再用关键词筛出 2 张，工具栏仍显示「已选 8 张 / 已导出 8 张」，导出会混入旧结果。

| 环节 | 位置 | 现状 |
|---|---|---|
| 输入触发 | `web/invoices.html:522-525` | `f_q` 的 `input` 事件挂了 350ms 防抖，直接调用 `load()` |
| 日期触发 | `web/invoices.html:526-527` | `f_from` / `f_to` 的 `change` 立即 `resetPageAndLoad()` |
| 选中状态 | `web/invoices.html:198, 382-400` | `selectedIds` 是全局集合，筛选变化从不清空；跨页勾选逻辑把它一直保留 |
| 导出关联 | `web/invoices.html:458-478` | `exportSelected()` 取全部 `selectedIds`，导出完成提示 `已导出 N 张` 常驻 |
| 隐藏问题 | `web/invoices.html:205-210, 249-257` | `currentFilters()` 每次从 DOM 实时读草稿值，翻页/排序会把用户未提交的输入当成筛选条件 |

结论：不是后端筛选错误。`/api/invoices`、`/api/stats` 的 `keyword` / `date_from` / `date_to` 组合过滤本身正常；问题全在前端「编辑中条件」与「已生效条件」未分离，且选中状态没有跟随筛选边界。

## 2. 目标与非目标

目标：

1. 关键字与日期都只在点「查询」、按回车或点「重置」时生效，输入过程不触发请求。
2. 每次提交查询或重置（无论条件是否变化）都清空所有勾选，清掉旧的「已导出 N 张」提示，导出只针对新结果里的勾选。
3. 翻页、改每页条数、排序不再偷读未提交的输入框内容。
4. 同一筛选条件内的跨页勾选继续保留。

非目标：

- 不修改后端 `/api/invoices`、`/api/stats`、`/api/export` 的契约。
- 不把筛选/选中状态搬进 `store.js`，不动公司页 iframe 交互。
- 不引入前端框架或构建步骤，保持原生 JS + 多页面架构。
- 不做导出结果的服务端二次筛选校验。

## 3. 设计

### 3.1 状态模型

- 在 `web/invoices.html` 新增 `appliedFilters`，作为筛选条件的唯一权威。`load()`、`loadStats()`、缓存指纹、翻页与排序只读它。
- `currentFilters()` 改为返回 `appliedFilters` 的副本，不再读 `f_q` / `f_from` / `f_to` 的当前值。
- `appliedFilters` 在 `initCrumb()` 之后初始化，确保带上 URL 注入的 `company_id`；公司下钻场景行为不变。
- 三个输入控件只保存草稿。除提交入口外，任何代码不得从 DOM 读筛选值。

### 3.2 触发入口

- 保留 `doSearch()` 作为唯一提交入口（按钮 `onclick` 与回车共用）：读取三个控件草稿 → 写入 `appliedFilters` → 清空 `selectedIds` → `setExp('')` → `currentPage = 1` → `load()`。
- `resetFilters()` 额外清空三个控件，然后走同一提交入口。
- 删除 `_sbTimer` 及 `f_q` 的 `input` 监听；`keydown` 回车改调 `doSearch()`。
- 删除 `f_from` / `f_to` 的 `change` 自动刷新监听。
- `doSearch()` 是同步函数，现有异步竞态防护（`_loadSeq`、`_statsSeq`）不改动。

### 3.3 选中与导出

- 清空选中只发生在提交查询或重置时（条件未变也清空）；翻页、改每页条数、排序不清空，保留跨页勾选能力。
- `exportSelected()`、`deleteSelected()`、`openAssignModal()`、`confirmAssign()` 继续消费 `selectedIds`，无需改动；筛选提交后它们自然拿不到旧 ID。
- `setExp('')` 在筛选提交时清掉「已导出 8 张」这类跨条件残留提示。导出进行中的进度提示不受影响。

### 3.4 异常与边界

- 加载失败后点「重试」仍走 `load()`，使用 `appliedFilters`，不会把草稿条件带进去。
- 空筛选结果下 `selectedIds` 已清空，全选框与计数同步归零（`syncSel()` 现有逻辑即可）。
- `web/index.js` 与公司页 iframe 不调用 `invoices.html` 的筛选函数，不受影响。

## 4. 验证

新增零依赖测试 `tests/test_invoice_filter_ui.py`，读取 `web/invoices.html` 源码断言：

1. 不存在 `f_q` 的 `input` 自动搜索监听、`f_from` / `f_to` 的 `change` 自动刷新监听。
2. 存在 `appliedFilters`，且 `currentFilters()` 返回它而非直接读 DOM。
3. `doSearch()` 中包含清空 `selectedIds` 与 `setExp('')`，回车与查询按钮都指向 `doSearch()`。
4. `resetFilters()` 走同一提交入口。

执行：`python -m unittest tests.test_invoice_filter_ui tests.test_search`；再跑项目现有相关测试确认无回归。

手工验收：

1. 在搜索框逐字输入「南沙」，列表和请求均不变化；点「查询」后才筛出目标记录。
2. 修改日期区间不触发刷新，点「查询」后生效。
3. 日期筛出 8 张并全选 → 输入关键词查询出 2 张 → 「已选」变为 0，「已导出 N 张」提示消失。
4. 新结果勾选 2 张后导出，zip 只含这 2 张。
5. 同一筛选条件内跨页勾选保留；翻页后计数不丢失。

## 5. 风险

源码断言测试对代码写法敏感，后续重构函数名可能误报；这是零前端测试基建下的最小成本守护，误报时同步更新测试即可。本次不引入 jsdom 等新依赖。
