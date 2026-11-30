"""
模板匹配回填引擎 (Template Matching Engine)。

业务场景：用户上传 xlsx 模板（含金额列和发票号回填列），系统从库内发票按金额匹配回填发票号。
  - 第一轮：一对一金额匹配（精确到分），相同金额时用发票备注做模糊校验打分
  - 第二轮：多对一凑票（模板多行金额相加 = 一张发票金额）

依赖 db.get_invoices_for_matching(buyer, date_from, date_to) 取候选发票。
"""
import io
import os
import time
from datetime import datetime, date, timedelta
from itertools import combinations

from openpyxl import load_workbook
from openpyxl.styles import Alignment

import db


# ----------------------------------------------------------- 配置对象
class MatchConfig:
    """匹配配置。支持属性访问；也可直接传 dict 给各匹配函数（用 _cfg_get 兼容）。"""

    def __init__(self, date_range_days=30, overwrite=False,
                 max_combo_size=10, group_time_budget=2.0,
                 max_one_to_many_size=10):
        self.date_range_days = date_range_days
        self.overwrite = overwrite
        self.max_combo_size = max_combo_size
        self.group_time_budget = group_time_budget
        # 一对多拆票：一张模板行最多由几张发票合并。None 表示用代码默认 10。
        self.max_one_to_many_size = max_one_to_many_size


def _cfg_get(config, name, default):
    """从 config（对象或 dict 或 None）读取字段，缺省返回 default。"""
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(name, default)
    return getattr(config, name, default)


# ----------------------------------------------------------- 列识别关键词
_KW_AMOUNT = ("金额", "支出")
_KW_INVOICE_NO = ("发票号", "开票号")
_KW_DATE = ("日期",)
_KW_BUYER = ("收款", "买方", "单位")
_KW_MERCHANT = ("商社", "销售方")


def _match_keywords(header_text, keywords):
    """表头单元格文本是否命中任一关键词。"""
    if not header_text:
        return False
    s = str(header_text)
    return any(kw in s for kw in keywords)


def _find_columns(headers):
    """扫描表头，识别 5 类列。返回 (columns_dict, ambiguous)。
    列索引为 0-based。某类列出现多个时取首个并标记 ambiguous。"""
    amount_cols, invoice_no_cols, date_cols, buyer_cols, merchant_cols = [], [], [], [], []
    for i, h in enumerate(headers):
        if _match_keywords(h, _KW_AMOUNT):
            amount_cols.append(i)
        if _match_keywords(h, _KW_INVOICE_NO):
            invoice_no_cols.append(i)
        if _match_keywords(h, _KW_DATE):
            date_cols.append(i)
        if _match_keywords(h, _KW_BUYER):
            buyer_cols.append(i)
        if _match_keywords(h, _KW_MERCHANT):
            merchant_cols.append(i)

    ambiguous = len(amount_cols) > 1 or len(invoice_no_cols) > 1

    def _first(cols):
        return cols[0] if cols else None

    return {
        "amount": _first(amount_cols),
        "invoice_no": _first(invoice_no_cols),
        "date": _first(date_cols),
        "buyer": _first(buyer_cols),
        "merchant": _first(merchant_cols),
    }, ambiguous


def _to_datetime(value):
    """把单元格值统一转成 datetime；无法解析返回 None。
    支持datetime/date对象，以及 %Y-%m-%d / %Y/%m/%d / %Y%m%d / %Y年%m月%d日 字符串。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str) and value.strip():
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", "%Y年%m月%d日"):
            try:
                return datetime.strptime(value.strip(), fmt)
            except ValueError:
                continue
    return None


def _buyer_match(inv_buyer, row_buyer):
    """买方模糊匹配：模板常是简写（如'南沙友谊'），库内是全称（如'广州南沙友谊人才服务有限公司'）。
    双向包含即视为匹配：任一方包含另一方。逻辑统一复用 db.buyer_match（公司归属也用同一套），避免分叉。"""
    return db.buyer_match(inv_buyer, row_buyer)


def _to_amount(value):
    """金额统一转 float；非数值返回 None。"""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------- 1. 模板解析
def parse_template(file_bytes):
    """解析 xlsx 模板字节，返回结构化信息。

    返回:
        {
            "columns": {amount/invoice_no/date/buyer/merchant: 列索引或None},  # 0-based
            "headers": [表头列表],
            "rows": [{"row_idx", "date", "merchant", "buyer", "amount", "existing_invoice_no"}, ...],
            "ambiguous": bool,
            "total_rows": int,
            "existing_invoice_no_count": int,
        }
    """
    wb = load_workbook(io.BytesIO(file_bytes), read_only=False, data_only=True)
    ws = wb.active
    headers = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    columns, ambiguous = _find_columns(headers)

    col = columns  # 别名简写
    rows = []
    existing_invoice_no_count = 0
    for r in range(2, ws.max_row + 1):
        # 先判全空行
        vals = [ws.cell(row=r, column=c).value for c in range(1, ws.max_column + 1)]
        if all(v is None or (isinstance(v, str) and v.strip() == "") for v in vals):
            continue

        def _get(idx):
            return ws.cell(row=r, column=idx + 1).value if idx is not None else None

        row_date = _to_datetime(_get(col["date"])) if col["date"] is not None else None
        merchant = _get(col["merchant"]) if col["merchant"] is not None else None
        buyer = _get(col["buyer"]) if col["buyer"] is not None else None
        amount = _to_amount(_get(col["amount"])) if col["amount"] is not None else None
        raw_no = _get(col["invoice_no"]) if col["invoice_no"] is not None else None
        existing_invoice_no = None
        if raw_no is not None and str(raw_no).strip() != "":
            existing_invoice_no = str(raw_no).strip()
            existing_invoice_no_count += 1

        rows.append({
            "row_idx": r,  # 1-based，对应原 xlsx 行号（含表头）
            "date": row_date,
            "merchant": merchant,
            "buyer": buyer,
            "amount": amount,
            "existing_invoice_no": existing_invoice_no,
        })

    wb.close()
    return {
        "columns": columns,
        "headers": headers,
        "rows": rows,
        "ambiguous": ambiguous,
        "total_rows": len(rows),
        "existing_invoice_no_count": existing_invoice_no_count,
    }


# ----------------------------------------------------------- 备注打分
def _score_candidate(remark, row_date, merchant):
    """备注模糊校验打分：含发放日期 +2，含商社名 +1。"""
    score = 0
    if remark and row_date:
        formats = [
            row_date.strftime("%Y%m%d"),
            row_date.strftime("%Y-%m-%d"),
            row_date.strftime("%Y/%m/%d"),
        ]
        if any(f in remark for f in formats):
            score += 2
    if remark and merchant and str(merchant) in remark:
        score += 1
    return score


# ----------------------------------------------------------- 未匹配原因
def _unmatched_reason(row, candidates, date_range_days):
    """生成未匹配行的可读原因，帮用户快速定位问题类别：
    行数据不完整 / 无候选发票 / 日期范围内无候选发票 / 金额不匹配。"""
    buyer = row.get("buyer")
    row_date = _to_datetime(row.get("date"))
    if row.get("amount") is None or row_date is None:
        return "行数据不完整（缺发放日期或金额）"

    buyer_candidates = [c for c in candidates if _buyer_match(c.get("buyer"), buyer)]
    if not buyer_candidates:
        return "无候选发票"

    date_end = row_date + timedelta(days=date_range_days)
    for c in buyer_candidates:
        inv_date = _to_datetime(c.get("invoice_date"))
        if inv_date is not None and row_date <= inv_date <= date_end:
            return "金额不匹配"
    return "日期范围内无候选发票"


# ----------------------------------------------------------- 0. 多对一预扫描
def find_reserved_rows(template_rows, candidates, config):
    """预扫描多对一组合，标记应"保留给多对一"的行，避免被第一轮一对一抢占。

    背景：一对一优先策略下，若某行金额恰好等于一张发票，第一轮会把它一对一匹配掉，
    可能破坏更优的多对一组合（同日同买方多行合并到一张大发票）。

    判定条件（同时满足）：
      1. 该行参与某个"同日同买方"的多对一组合（组合内各行发放日期相同）
      2. 组合金额合计等于某张可用发票金额（发票日期在 [发放日, 发放日+date_range_days] 内，
         与 match_many_to_one 的实际执行口径一致；日期范围外的发票凑不成真实组合）
      3. 该行自身金额恰好等于某张可用发票金额（即会被一对一抢走）

    满足以上条件的行加入 reserved_row_idxs，第一轮一对一将跳过它们。

    返回 set(row_idx)。
    """
    max_combo_size = _cfg_get(config, "max_combo_size", 10)
    overwrite = _cfg_get(config, "overwrite", False)
    date_range_days = _cfg_get(config, "date_range_days", 30)

    # 待匹配行按 buyer 分组（跳过已有发票号且不覆盖的行）
    groups = {}
    for row in template_rows:
        if row.get("existing_invoice_no") and not overwrite:
            continue
        if row.get("amount") is None or row.get("date") is None:
            continue
        groups.setdefault(row.get("buyer"), []).append(row)

    if not groups:
        return set()

    # 收集每个 buyer 下的候选发票（预解析日期）
    buyer_invoices = {}
    for inv in candidates:
        inv_date = _to_datetime(inv.get("invoice_date"))
        if inv_date is None:
            continue
        for buyer in groups:
            if _buyer_match(inv.get("buyer"), buyer):
                buyer_invoices.setdefault(buyer, []).append(
                    (inv_date, round(inv.get("amount", 0) or 0, 2)))

    reserved = set()
    for buyer, rows in groups.items():
        invs = buyer_invoices.get(buyer)
        if not invs:
            continue

        # 同日分组（同一天发放的行倾向于合并到一张发票）
        by_date = {}
        for r in rows:
            d = _to_datetime(r.get("date"))
            if d is None:
                continue
            by_date.setdefault(d.date(), []).append(r)

        for d, drows in by_date.items():
            if len(drows) < 2:
                continue
            # 该发放日日期范围内的发票金额集合（一对一与多对一在同日组合下范围一致）
            date_start = datetime(d.year, d.month, d.day)
            date_end = date_start + timedelta(days=date_range_days)
            inv_amounts = {amt for inv_date, amt in invs if date_start <= inv_date <= date_end}
            if not inv_amounts:
                continue
            upper = min(max_combo_size, len(drows))
            for size in range(2, upper + 1):
                for combo in combinations(drows, size):
                    combo_sum = round(sum(r["amount"] for r in combo), 2)
                    if combo_sum not in inv_amounts:
                        continue
                    # 组合成立：标记组合内"金额恰好等于某张发票"的行
                    for r in combo:
                        if round(r["amount"], 2) in inv_amounts:
                            reserved.add(r["row_idx"])
    return reserved


# ----------------------------------------------------------- 1. 一对一匹配
def match_one_to_one(template_rows, candidates, config, reserved_row_idxs=None):
    """第一轮：一对一金额匹配。

    对每个待匹配行（existing_invoice_no 为空 或 overwrite=True）：
      - 按 buyer + 日期范围 [行日期, 行日期+date_range_days] 筛选候选
      - 金额精确匹配（round 到分）
      - 多候选用备注打分，取最高分
      - 已匹配发票加入 used_invoice_ids，不再复用

    返回 [{"row_idx","amount","invoice_no","invoice_id","match_type":"one_to_one","score"}, ...]

    reserved_row_idxs: 预扫描标记的"保留给多对一"的行 idx 集合，这些行在第一轮跳过，
        留给第二轮多对一消化（避免一对一抢占关键行破坏同日合并组合）。
    """
    date_range_days = _cfg_get(config, "date_range_days", 30)
    overwrite = _cfg_get(config, "overwrite", False)
    if reserved_row_idxs is None:
        reserved_row_idxs = set()

    used_invoice_ids = set()
    matched = []
    for row in template_rows:
        # 已有发票号且不覆盖 → 跳过
        if row.get("existing_invoice_no") and not overwrite:
            continue
        # 预扫描保留行 → 跳过，留给多对一
        if row["row_idx"] in reserved_row_idxs:
            continue
        row_date = _to_datetime(row.get("date"))
        buyer = row.get("buyer")
        amount = row.get("amount")
        if row_date is None or amount is None:
            continue

        date_start = row_date
        date_end = row_date + timedelta(days=date_range_days)
        target_amount = round(amount, 2)

        avail = []
        for inv in candidates:
            if inv.get("id") in used_invoice_ids:
                continue
            if not _buyer_match(inv.get("buyer"), buyer):
                continue
            # 库内 invoice_date 可能是"2026年07月10日"等中文格式，统一解析成 date 比较
            inv_date = _to_datetime(inv.get("invoice_date"))
            if inv_date is None or inv_date < date_start or inv_date > date_end:
                continue
            if round(inv.get("amount", 0) or 0, 2) != target_amount:
                continue
            avail.append(inv)

        if not avail:
            continue

        scored = [
            (_score_candidate(inv.get("remark"), row_date, row.get("merchant")), inv)
            for inv in avail
        ]
        max_score = max(s for s, _ in scored)
        # 同分 tie-break：取发票日期最早的（候选已按 invoice_date ASC，但多 buyer 合并后不保证，显式排序更稳）
        best = [inv for s, inv in scored if s == max_score]
        chosen = min(best, key=lambda inv: _to_datetime(inv.get("invoice_date")) or datetime.max)
        used_invoice_ids.add(chosen["id"])

        matched.append({
            "row_idx": row["row_idx"],
            "amount": target_amount,
            "invoice_no": chosen["invoice_no"],
            "invoice_id": chosen["id"],
            "match_type": "one_to_one",
            "score": max_score,
        })
    return matched


# ----------------------------------------------------------- 3. 多对一凑票
def match_many_to_one(unmatched_rows, remaining_candidates, config):
    """第二轮：多对一凑票。同一买方下，多行金额相加等于一张发票金额。

    - 按 buyer 分组
    - 日期范围：组内最早发放日期 ~ 组内最晚发放日期 + date_range_days
    - 子集和：找 2~max_combo_size 行的组合，round 后等于某张发票金额
    - 单组时间预算 group_time_budget（默认 2 秒），超时跳过

    返回 [{"row_idx","amount","invoice_no","invoice_id","match_type":"many_to_one","group_id"}, ...]
    """
    date_range_days = _cfg_get(config, "date_range_days", 30)
    max_combo_size = _cfg_get(config, "max_combo_size", 5)
    group_time_budget = _cfg_get(config, "group_time_budget", 2.0)

    # 按 buyer 分组
    groups = {}
    for row in unmatched_rows:
        groups.setdefault(row.get("buyer"), []).append(row)

    matched = []
    group_counter = 0
    for buyer, rows in groups.items():
        dates = [_to_datetime(r.get("date")) for r in rows if _to_datetime(r.get("date"))]
        if not dates:
            continue
        date_start = min(dates)
        date_end = max(dates) + timedelta(days=date_range_days)

        # 该买方下日期范围内的候选发票
        buyer_invoices = []
        for inv in remaining_candidates:
            if not _buyer_match(inv.get("buyer"), buyer):
                continue
            inv_date = _to_datetime(inv.get("invoice_date"))
            if inv_date is None or inv_date < date_start or inv_date > date_end:
                continue
            buyer_invoices.append(inv)
        if not buyer_invoices:
            continue

        # 金额 → 发票列表（round 到分，避免浮点误差）
        amount_to_inv = {}
        for inv in buyer_invoices:
            amount_to_inv.setdefault(round(inv["amount"], 2), []).append(inv)

        used_invoice_ids = set()
        available_rows = [r for r in rows if r.get("amount") is not None]
        start_t = time.time()

        for size in range(2, max_combo_size + 1):
            if time.time() - start_t > group_time_budget:
                break
            if len(available_rows) < size:
                break
            # 反复尝试当前 size 的组合，直到无新匹配
            while True:
                if time.time() - start_t > group_time_budget:
                    break
                found = None
                for combo in combinations(available_rows, size):
                    if time.time() - start_t > group_time_budget:
                        break
                    combo_sum = round(sum(r["amount"] for r in combo), 2)
                    invs = amount_to_inv.get(combo_sum, [])
                    chosen_inv = next((inv for inv in invs if inv["id"] not in used_invoice_ids), None)
                    if chosen_inv:
                        found = (combo, chosen_inv)
                        break
                if not found:
                    break
                combo, chosen_inv = found
                used_invoice_ids.add(chosen_inv["id"])
                group_counter += 1
                combo_row_ids = set(id(r) for r in combo)
                for r in combo:
                    matched.append({
                        "row_idx": r["row_idx"],
                        "amount": round(r["amount"], 2),
                        "invoice_no": chosen_inv["invoice_no"],
                        "invoice_id": chosen_inv["id"],
                        "match_type": "many_to_one",
                        "group_id": group_counter,
                    })
                available_rows = [r for r in available_rows if id(r) not in combo_row_ids]
                if len(available_rows) < size:
                    break
    return matched


# ----------------------------------------------------------- 3.5 一对多拆票
def match_one_to_many(unmatched_rows, remaining_candidates, config, used_invoice_ids=None):
    """第三轮：一对多拆票。一行模板金额 = 多张未用发票金额合计。

    场景：一笔支出由多张发票合并开具（如 1,262,831.61 = 1,259,925.57 + 2,906.04）。
    回填格式：多张发票号用换行符分隔（单元格内换行，配合 wrap_text 显示）。

    - 按 buyer + 日期范围筛选候选
    - 子集和：找 2~max_one_to_many_size 张发票组合，round 后等于行金额
    - 单张金额超过行金额的发票直接排除（剪枝）
    - 时间预算 group_time_budget（默认 2 秒）防组合爆炸
    - 按行金额降序处理（大金额行更难凑，优先消化）

    返回 [{"row_idx","amount","invoice_no","invoice_ids":[...],"match_type":"one_to_many"}, ...]
    used_invoice_ids 会被本函数原地追加消耗的发票 id。
    """
    max_one_to_many_size = _cfg_get(config, "max_one_to_many_size", 10)
    date_range_days = _cfg_get(config, "date_range_days", 30)
    group_time_budget = _cfg_get(config, "group_time_budget", 2.0)
    if used_invoice_ids is None:
        used_invoice_ids = set()

    # 按金额降序处理（大金额行组合搜索成本高，优先消化）
    rows_todo = [r for r in unmatched_rows
                 if r.get("amount") is not None and r.get("date") is not None]
    rows_todo.sort(key=lambda r: r["amount"], reverse=True)

    matched = []
    for row in rows_todo:
        row_date = _to_datetime(row.get("date"))
        buyer = row.get("buyer")
        target = round(row["amount"], 2)

        date_start = row_date
        date_end = row_date + timedelta(days=date_range_days)

        avail = []
        for inv in remaining_candidates:
            if inv["id"] in used_invoice_ids:
                continue
            if not _buyer_match(inv.get("buyer"), buyer):
                continue
            inv_date = _to_datetime(inv.get("invoice_date"))
            if inv_date is None or inv_date < date_start or inv_date > date_end:
                continue
            if round(inv.get("amount", 0) or 0, 2) > target:
                continue  # 单张超目标，剪枝
            avail.append(inv)

        if len(avail) < 2:
            continue

        # 按金额升序排序，便于子集和搜索早停
        avail.sort(key=lambda inv: round(inv.get("amount", 0) or 0, 2))
        upper = min(max_one_to_many_size, len(avail))

        start_t = time.time()
        found = None
        for size in range(2, upper + 1):
            if time.time() - start_t > group_time_budget:
                break
            for combo in combinations(avail, size):
                if time.time() - start_t > group_time_budget:
                    break
                if round(sum(c["amount"] for c in combo), 2) == target:
                    found = combo
                    break
            if found:
                break

        if not found:
            continue

        for inv in found:
            used_invoice_ids.add(inv["id"])
        # 按发票号升序固定顺序：保证 invoice_no 与 invoice_ids 一一对应，且同一批
        # 候选的组合结果可复现（否则组合遍历顺序变化会让回填内容抖动）。
        found = sorted(found, key=lambda x: str(x.get("invoice_no") or ""))
        invoice_nos = "\n".join(str(inv.get("invoice_no") or "") for inv in found)
        matched.append({
            "row_idx": row["row_idx"],
            "amount": target,
            "invoice_no": invoice_nos,
            "invoice_ids": [inv["id"] for inv in found],
            "match_type": "one_to_many",
        })
    return matched


# ----------------------------------------------------------- 4. 结果组装
def build_result(template_rows, matched, unmatched, template_info, overwrite=False):
    """组装最终匹配结果。

    返回:
        {
            "matched": [...],
            "unmatched": [{"row_idx","amount","reason"}, ...],
            "skipped": [{"row_idx","reason":"已有发票号"}, ...],
            "template_info": {...},
            "stats": {"matched","many_to_one_groups","unmatched","skipped"},
        }
    overwrite=True 时，已填发票号的行不再归入 skipped（它们参与了匹配，
    未匹配上的已在 unmatched 中）。
    """
    matched_row_idxs = {m["row_idx"] for m in matched}

    skipped = []
    if not overwrite:
        for row in template_rows:
            if row.get("existing_invoice_no") and row["row_idx"] not in matched_row_idxs:
                skipped.append({"row_idx": row["row_idx"], "reason": "已有发票号"})

    many_to_one_groups = {
        m["group_id"] for m in matched
        if m.get("match_type") == "many_to_one" and m.get("group_id") is not None
    }
    one_to_many_count = sum(1 for m in matched if m.get("match_type") == "one_to_many")

    return {
        "matched": matched,
        "unmatched": unmatched,
        "skipped": skipped,
        "template_info": template_info,
        "stats": {
            "matched": len(matched),
            "many_to_one_groups": len(many_to_one_groups),
            "one_to_many": one_to_many_count,
            "unmatched": len(unmatched),
            "skipped": len(skipped),
        },
    }


# ----------------------------------------------------------- 5. 生成回填 xlsx
DETAIL_HEADERS = ["清单行号", "发票号码", "发票金额", "开票日期", "销售方",
                  "买方主体", "所属公司", "邮箱", "匹配类型", "PDF文件"]


def _item_invoice_ids(item):
    """从一条 confirmed 记录里取发票 ID 列表，兼容新版 invoice_ids 与旧版 invoice_id。"""
    raw = item.get("invoice_ids")
    if raw is None:
        one = item.get("invoice_id")
        raw = [one] if one is not None else []
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    out = []
    for v in raw:
        try:
            out.append(int(v))
        except (TypeError, ValueError):
            continue
    return out


def normalize_confirmed(confirmed_matched):
    """把前端勾选列表归一化为 (ids, row_idx_by_id)。

    ids 保序去重；row_idx_by_id 记录每张发票归属的清单行号（取首次出现）。
    纯函数，不依赖 DB，便于离线单测。
    """
    ids = []
    seen = set()
    row_idx_by_id = {}
    for item in confirmed_matched or []:
        try:
            row_idx = int(item.get("row_idx"))
        except (TypeError, ValueError):
            continue
        for iid in _item_invoice_ids(item):
            if iid in seen:
                continue
            seen.add(iid)
            ids.append(iid)
            row_idx_by_id[iid] = row_idx
    return ids, row_idx_by_id


def build_detail_rows(confirmed_matched, row_idx_by_id, invoice_rows, arcname_by_id=None):
    """把 DB 发票行组装成「发票明细」的一票一行数据。

    arcname_by_id 可选：zip 内实际 PDF 路径，用于让明细与打包文件一一对应。
    传了 map 但某张发票不在其中，说明磁盘上找不到 PDF，标注「PDF文件缺失」，
    避免清单里出现一个永远找不到的文件名。不传 map 时退回磁盘 pdf_path 的
    文件名（旧行为，兼容「只回填不打包」与单测）。按清单行号、发票号升序输出。
    """
    has_pdf_map = arcname_by_id is not None
    arcname_by_id = arcname_by_id or {}
    by_id = {int(r["id"]): r for r in invoice_rows if r.get("id") is not None}
    meta_by_id = {}
    for item in confirmed_matched or []:
        try:
            row_idx = int(item.get("row_idx"))
        except (TypeError, ValueError):
            continue
        for iid in _item_invoice_ids(item):
            meta_by_id.setdefault(iid, (row_idx, item.get("match_type") or ""))

    rows = []
    for iid, r in by_id.items():
        row_idx, match_type = meta_by_id.get(iid, (row_idx_by_id.get(iid, ""), ""))
        disk_name = os.path.basename((r.get("pdf_path") or "").replace("\\", "/"))
        if iid in arcname_by_id:
            pdf = arcname_by_id[iid] or disk_name
        elif has_pdf_map:
            pdf = "（PDF文件缺失）"
        else:
            pdf = disk_name
        rows.append({
            "清单行号": row_idx,
            "发票号码": r.get("invoice_no") or "",
            "发票金额": r.get("amount") or 0,
            "开票日期": r.get("invoice_date") or "",
            "销售方": r.get("seller") or "",
            "买方主体": r.get("buyer") or "",
            "所属公司": r.get("company_name") or "",
            "邮箱": r.get("account_email") or r.get("account_name") or "",
            "匹配类型": match_type,
            "PDF文件": pdf,
        })
    rows.sort(key=lambda d: (d["清单行号"] if isinstance(d["清单行号"], int) else 10**9,
                            str(d["发票号码"])))
    return rows


def validate_detail_rows(confirmed_matched, detail_rows, tol=0.01):
    """金额自检：明细里每张发票的金额合计应与主表该行的支出金额一致。

    many_to_one 跳过（一张发票对应多个清单行，按行比较必然不等，属正常业务）；
    amount 缺失也跳过。返回错误描述列表，空列表表示通过。
    """
    sums = {}
    for d in detail_rows or []:
        ridx = d.get("清单行号")
        if not isinstance(ridx, int):
            continue
        try:
            amt = float(d.get("发票金额") or 0)
        except (TypeError, ValueError):
            amt = 0.0
        sums[ridx] = sums.get(ridx, 0.0) + amt

    errors = []
    for item in confirmed_matched or []:
        if (item.get("match_type") or "") == "many_to_one":
            continue
        if item.get("amount") in (None, ""):
            continue
        try:
            expected = round(float(item["amount"]), 2)
            ridx = int(item["row_idx"])
        except (TypeError, ValueError, KeyError):
            continue
        got = round(sums.get(ridx, 0.0), 2)
        if abs(got - expected) > tol:
            errors.append(f"清单行 {ridx} 金额不一致：明细合计 {got:.2f}，主表 {expected:.2f}")
    return errors


def _normalize_invoice_nos(value):
    """多张发票号统一为去重、升序、换行分隔的字符串；单张原样返回。"""
    if value is None:
        return ""
    s = str(value)
    for sep in ("\r", ",", ";", "；", "、"):
        s = s.replace(sep, "\n")
    parts = [p.strip() for p in s.split("\n") if p.strip()]
    if not parts:
        return ""
    return "\n".join(sorted(set(parts)))


def _append_detail_sheet(wb, detail_rows, pdf_header=None):
    """在模板副本里追加「发票明细」sheet；同名时自动加序号，不覆盖原有表。"""
    name = "发票明细"
    if name in wb.sheetnames:
        n = 2
        while f"{name}_{n}" in wb.sheetnames:
            n += 1
        name = f"{name}_{n}"
    ws = wb.create_sheet(name)
    # pdf_header 仅用于「只回填不打包」场景：列头标注路径语义，避免被误认为可点击链接。
    ws.append([pdf_header if (pdf_header and h == "PDF文件") else h for h in DETAIL_HEADERS])
    for d in detail_rows:
        ws.append([d.get(h, "") for h in DETAIL_HEADERS])
    ws.freeze_panes = "A2"
    last_col = chr(ord("A") + len(DETAIL_HEADERS) - 1)
    ws.auto_filter.ref = f"A1:{last_col}{len(detail_rows) + 1}"
    for i, h in enumerate(DETAIL_HEADERS, 1):
        letter = chr(ord("A") + i - 1)
        ws.column_dimensions[letter].width = 34 if h == "PDF文件" else (
            24 if h in ("发票号码", "买方主体", "销售方") else 14)
        if h == "发票金额":
            for row in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                row[0].number_format = "#,##0.00"
    return ws


def generate_filled_xlsx(template_bytes, columns_map, confirmed_matched, detail_rows=None,
                         pdf_header=None):
    """在原模板的回填列填入发票号，可选追加「发票明细」sheet，返回新 xlsx 字节。

    - columns_map["invoice_no"]: 回填列的 0-based 索引
    - confirmed_matched: [{"row_idx", "invoice_no", "invoice_ids", ...}, ...]
      row_idx 对应原 xlsx 行号（1-based，含表头）
    - detail_rows: build_detail_rows() 产出的一票一行明细；None 表示不追加明细表
    - pdf_header: 覆盖明细表「PDF文件」列头（只回填不打包时标注「库内路径·未打包」）
    - 用 load_workbook 保留原格式；主表行数与结构不变
    """
    wb = load_workbook(io.BytesIO(template_bytes))
    ws = wb.active
    inv_col = columns_map.get("invoice_no") if columns_map else None
    if inv_col is not None:
        col_1based = inv_col + 1  # 0-based → openpyxl 1-based
        for item in confirmed_matched:
            try:
                row_idx = int(item["row_idx"])
            except (KeyError, TypeError, ValueError):
                continue
            cell = ws.cell(row=row_idx, column=col_1based)
            nos = _normalize_invoice_nos(item.get("invoice_no"))
            cell.value = nos
            n = len(nos.splitlines()) if nos else 1
            if n > 1:
                cell.alignment = Alignment(wrapText=True, vertical="top")
                dim = ws.row_dimensions[row_idx]
                dim.height = max(dim.height or 15, 15 * n)
    if detail_rows:
        _append_detail_sheet(wb, detail_rows, pdf_header=pdf_header)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


# ----------------------------------------------------------- 6. 完整流程
def run_match(template_bytes, columns_map, config, date_range_days, overwrite):
    """完整匹配流程：解析 → 取候选（排除已占用发票+去重） → 预扫描保留
    → 一对一 → 多对一 → 保留行回退一对一 → 一对多拆票 → 组装结果。

    参数:
        template_bytes: xlsx 文件字节
        columns_map: 列映射覆盖（可选，None 用自动识别）；键 amount/invoice_no/date/buyer/merchant
        config: 额外配置对象/dict（可选，用于 max_combo_size/group_time_budget）
        date_range_days: 日期范围天数（显式传入，覆盖 config）
        overwrite: 是否覆盖已有发票号（显式传入）

    返回 build_result 的结构。
    """
    cfg = MatchConfig(date_range_days=date_range_days, overwrite=overwrite)
    if config is not None:
        cfg.max_combo_size = _cfg_get(config, "max_combo_size", 10)
        cfg.group_time_budget = _cfg_get(config, "group_time_budget", 2.0)
        cfg.max_one_to_many_size = _cfg_get(config, "max_one_to_many_size", 10)

    template_info = parse_template(template_bytes)

    # 用 columns_map 覆盖自动识别的列
    cols = dict(template_info["columns"])
    if columns_map:
        for k, v in columns_map.items():
            if v is not None:
                cols[k] = v
    template_info["columns"] = cols

    template_rows = template_info["rows"]

    # 按买方取候选发票（日期范围取该买方所有行的最早~最晚+N天）
    buyers = {r.get("buyer") for r in template_rows if r.get("buyer")}
    all_candidates = []
    for buyer in buyers:
        bdates = [r["date"] for r in template_rows
                  if r.get("buyer") == buyer and r.get("date")]
        if not bdates:
            continue
        d_from = min(bdates).strftime("%Y-%m-%d")
        d_to = (max(bdates) + timedelta(days=date_range_days)).strftime("%Y-%m-%d")
        all_candidates.extend(db.get_invoices_for_matching(buyer, d_from, d_to))

    # 不覆盖模式下，已填发票号的行隐含占用了对应库内发票，从候选中排除，
    # 防止其他行（尤其多对一组合）把同一张发票再回填一遍（发票重复使用）。
    # 一对多拆票回填的发票号可能含换行分隔的多张，逐张拆开比对。
    existing_nos = set()
    if not overwrite:
        for row in template_rows:
            no = row.get("existing_invoice_no")
            if not no:
                continue
            for piece in str(no).split("\n"):
                piece = piece.strip()
                if piece:
                    existing_nos.add(piece)

    # 多 buyer 模糊匹配可能重复取到同一张发票，按 id 去重
    # （否则一对多组合可能选出两张同一发票，把同一发票号回填两遍）
    seen_ids = set()
    deduped = []
    for inv in all_candidates:
        if inv["id"] in seen_ids:
            continue
        if str(inv.get("invoice_no") or "") in existing_nos:
            continue
        seen_ids.add(inv["id"])
        deduped.append(inv)
    all_candidates = deduped

    # 第 0 步：预扫描多对一组合，标记应保留给多对一的行（避免被一对一抢占）
    reserved_row_idxs = find_reserved_rows(template_rows, all_candidates, cfg)

    # 第一轮：一对一（跳过保留行）
    matched = match_one_to_one(template_rows, all_candidates, cfg, reserved_row_idxs)
    matched_row_idxs = {m["row_idx"] for m in matched}
    used_invoice_ids = {m["invoice_id"] for m in matched}

    # 收集未匹配行 + 原因
    unmatched_rows = []
    unmatched = []
    for row in template_rows:
        if row.get("existing_invoice_no") and not overwrite:
            continue  # 跳过（已有发票号）
        if row["row_idx"] in matched_row_idxs:
            continue
        unmatched_rows.append(row)
        amt = round(row["amount"], 2) if row.get("amount") is not None else None
        unmatched.append({
            "row_idx": row["row_idx"],
            "amount": amt,
            "reason": _unmatched_reason(row, all_candidates, date_range_days),
        })

    # 第二轮：多对一（多行金额合计 = 一张发票）
    remaining_candidates = [c for c in all_candidates if c["id"] not in used_invoice_ids]
    m2o = match_many_to_one(unmatched_rows, remaining_candidates, cfg)
    matched.extend(m2o)
    m2o_row_idxs = {m["row_idx"] for m in m2o}
    used_invoice_ids.update(m["invoice_id"] for m in m2o)
    # 从 unmatched 中移除已被多对一匹配的行
    unmatched = [u for u in unmatched if u["row_idx"] not in m2o_row_idxs]
    unmatched_rows = [r for r in unmatched_rows if r["row_idx"] not in m2o_row_idxs]

    # 第二轮半：保留行回退一对一。
    # 预扫描保留的前提是"多对一组合能成立"，但组合目标发票可能已被组合外的行
    # 一对一抢走（先于保留行处理），组合因发票被占而失败。此时保留行被白白跳过
    # 了第一轮，兜底回退一对一，保证保留决策"最差不劣于不保留"。
    reserved_left = [r for r in unmatched_rows if r["row_idx"] in reserved_row_idxs]
    if reserved_left:
        remaining_candidates = [c for c in all_candidates if c["id"] not in used_invoice_ids]
        fb = match_one_to_one(reserved_left, remaining_candidates, cfg)
        matched.extend(fb)
        fb_row_idxs = {m["row_idx"] for m in fb}
        used_invoice_ids.update(m["invoice_id"] for m in fb)
        unmatched = [u for u in unmatched if u["row_idx"] not in fb_row_idxs]
        unmatched_rows = [r for r in unmatched_rows if r["row_idx"] not in fb_row_idxs]

    # 第三轮：一对多拆票（一行金额 = 多张发票合计）
    remaining_candidates = [c for c in all_candidates if c["id"] not in used_invoice_ids]
    o2m = match_one_to_many(unmatched_rows, remaining_candidates, cfg, used_invoice_ids)
    matched.extend(o2m)
    o2m_row_idxs = {m["row_idx"] for m in o2m}
    unmatched = [u for u in unmatched if u["row_idx"] not in o2m_row_idxs]

    return build_result(template_rows, matched, unmatched, template_info, overwrite=overwrite)
