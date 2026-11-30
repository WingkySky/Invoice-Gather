"""
一对多拆票导出链路的离线回归测试。

复刻的 bug：匹配层对 one_to_many 只返回 invoice_ids（数组），
前端只取单数 invoice_id → undefined → JSON.stringify 丢字段 → 后端 ids 为空
→ 整行的 PDF 一张都没进 zip。

覆盖：
  1. normalize_confirmed 展开一对多 ID、去重、兼容旧版单值字段
  2. build_detail_rows 一票一行、带清单行号、顺序稳定
  3. validate_detail_rows 金额自检通过与失败、many_to_one 跳过
  4. generate_filled_xlsx 追加「发票明细」sheet、换行规范化、行高、表名冲突
  5. match_one_to_many 的 invoice_no 与 invoice_ids 顺序一致且可复现
"""
import io
import os
import sys
import unittest
from datetime import datetime

from openpyxl import Workbook, load_workbook

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import matching


def _template_bytes(with_detail_sheet=False):
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["发放日期", "所属部门", "商社", "收款单位", "支出金额", "发票号码", "批次", "备注"])
    ws.append(["2026-11-10", "发展部", "欧泰谱", "友谊人力", 153270.70, "", "", ""])
    ws.append(["2026-11-11", "一部", "看见文化", "友谊对外", 25847.50, "", "", ""])
    if with_detail_sheet:
        ws2 = wb.create_sheet("发票明细")
        ws2.append(["原有内容"])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _invoice_rows():
    return [
        {"id": 101, "invoice_no": "24412000000123456790", "amount": 3270.70,
         "invoice_date": "2026年11月08日", "seller": "身边云", "buyer": "友谊人力",
         "company_name": "", "account_email": "a@example.com", "account_name": "",
         "pdf_path": "data/pdfs/101.pdf"},
        {"id": 102, "invoice_no": "24412000000123456789", "amount": 150000.00,
         "invoice_date": "2026年11月08日", "seller": "身边云", "buyer": "友谊人力",
         "company_name": "友谊人力", "account_email": "a@example.com", "account_name": "",
         "pdf_path": "data/pdfs/102.pdf"},
        {"id": 103, "invoice_no": "24412000000123456791", "amount": 25847.50,
         "invoice_date": "2026年11月09日", "seller": "看见文化", "buyer": "友谊对外",
         "company_name": "", "account_email": "b@example.com", "account_name": "",
         "pdf_path": "data/pdfs/103.pdf"},
    ]


def _confirmed():
    return [
        {"row_idx": 2, "invoice_no": "24412000000123456789\n24412000000123456790",
         "invoice_ids": [102, 101], "amount": 153270.70, "match_type": "one_to_many"},
        {"row_idx": 3, "invoice_no": "24412000000123456791",
         "invoice_ids": [103], "amount": 25847.50, "match_type": "one_to_one"},
    ]


class NormalizeConfirmedTest(unittest.TestCase):
    def test_expands_one_to_many_and_dedupes(self):
        confirmed = _confirmed()
        # 再塞一条重复引用，验证保序去重
        confirmed.append({"row_idx": 4, "invoice_ids": [102, 999],
                          "amount": 1.0, "match_type": "one_to_one"})
        ids, by_row = matching.normalize_confirmed(confirmed)
        self.assertEqual(ids, [102, 101, 103, 999])
        self.assertEqual(by_row, {102: 2, 101: 2, 103: 3, 999: 4})

    def test_legacy_single_invoice_id(self):
        """旧前端只传单值 invoice_id 时行为不退化。"""
        ids, by_row = matching.normalize_confirmed([
            {"row_idx": 5, "invoice_no": "X", "invoice_id": 77},
            {"row_idx": 6, "invoice_no": "Y", "invoice_id": 78},
        ])
        self.assertEqual(ids, [77, 78])
        self.assertEqual(by_row, {77: 5, 78: 6})

    def test_empty_and_invalid_ids(self):
        self.assertEqual(matching.normalize_confirmed([]), ([], {}))
        self.assertEqual(matching.normalize_confirmed([{"row_idx": 2, "invoice_ids": [None, "x"]}]),
                         ([], {}))


class DetailRowsTest(unittest.TestCase):
    def test_one_invoice_per_line_with_row_idx(self):
        confirmed = _confirmed()
        ids, by_row = matching.normalize_confirmed(confirmed)
        rows = matching.build_detail_rows(confirmed, by_row, _invoice_rows())
        self.assertEqual(len(rows), 3)
        self.assertEqual([d["清单行号"] for d in rows], [2, 2, 3])
        # 同一清单行内按发票号升序
        self.assertEqual([d["发票号码"] for d in rows[:2]],
                         ["24412000000123456789", "24412000000123456790"])
        self.assertEqual(rows[0]["匹配类型"], "one_to_many")
        self.assertEqual(rows[0]["PDF文件"], "102.pdf")
        self.assertEqual(rows[0]["所属公司"], "友谊人力")

    def test_arcname_overrides_pdf_basename(self):
        """打包后重建的明细，「PDF文件」列必须逐行等于 zip 内路径。"""
        confirmed = _confirmed()
        ids, by_row = matching.normalize_confirmed(confirmed)
        arcs = {101: "pdfs/r2_02_24412000000123456790.pdf",
                102: "pdfs/r2_01_24412000000123456789.pdf",
                103: "pdfs/r3_03_24412000000123456791.pdf"}
        rows = matching.build_detail_rows(confirmed, by_row, _invoice_rows(),
                                          arcname_by_id=arcs)
        by_no = {d["发票号码"]: d["PDF文件"] for d in rows}
        self.assertEqual(by_no, {
            "24412000000123456789": "pdfs/r2_01_24412000000123456789.pdf",
            "24412000000123456790": "pdfs/r2_02_24412000000123456790.pdf",
            "24412000000123456791": "pdfs/r3_03_24412000000123456791.pdf",
        })
        self.assertFalse(any(v in ("101.pdf", "102.pdf", "103.pdf") for v in by_no.values()))

    def test_missing_pdf_is_marked_when_map_given(self):
        """传了打包路径表但某张发票不在其中 = 磁盘上没这个文件，不能留假文件名。"""
        confirmed = _confirmed()
        ids, by_row = matching.normalize_confirmed(confirmed)
        rows = matching.build_detail_rows(confirmed, by_row, _invoice_rows(),
                                          arcname_by_id={102: "pdfs/r2_01_x.pdf"})
        self.assertEqual(rows[0]["PDF文件"], "pdfs/r2_01_x.pdf")
        self.assertEqual([d["PDF文件"] for d in rows[1:]],
                         ["（PDF文件缺失）", "（PDF文件缺失）"])

    def test_validate_pass_and_fail(self):
        confirmed = _confirmed()
        ids, by_row = matching.normalize_confirmed(confirmed)
        rows = matching.build_detail_rows(confirmed, by_row, _invoice_rows())
        self.assertEqual(matching.validate_detail_rows(confirmed, rows), [])

        broken = [dict(d) for d in rows]
        broken[0]["发票金额"] = 100000.00
        errs = matching.validate_detail_rows(confirmed, broken)
        self.assertEqual(len(errs), 1)
        self.assertIn("金额不一致", errs[0])
        self.assertIn("清单行 2", errs[0])

    def test_validate_skips_many_to_one_and_missing_amount(self):
        """多对一是一张发票对应多行，按行比较必然不等，必须跳过。"""
        confirmed = [
            {"row_idx": 7, "amount": 100.0, "invoice_ids": [1], "match_type": "many_to_one"},
            {"row_idx": 8, "amount": 200.0, "invoice_ids": [2], "match_type": "many_to_one"},
            {"row_idx": 9, "invoice_ids": [3], "match_type": "one_to_one"},
        ]
        self.assertEqual(matching.validate_detail_rows(confirmed, []), [])


class FilledXlsxTest(unittest.TestCase):
    def test_appends_detail_sheet_and_keeps_main_rows(self):
        confirmed = _confirmed()
        ids, by_row = matching.normalize_confirmed(confirmed)
        detail = matching.build_detail_rows(confirmed, by_row, _invoice_rows())
        out = matching.generate_filled_xlsx(
            _template_bytes(), {"invoice_no": 5}, confirmed, detail_rows=detail)
        wb = load_workbook(io.BytesIO(out))
        self.assertIn("发票明细", wb.sheetnames)
        main = wb["Sheet1"]
        self.assertEqual(main.max_row, 3)  # 主表结构零改动，没有拆行
        cell = main.cell(row=2, column=6)
        self.assertEqual(cell.value, "24412000000123456789\n24412000000123456790")
        self.assertTrue(cell.alignment.wrap_text)
        self.assertGreaterEqual(main.row_dimensions[2].height, 30)
        self.assertEqual(main.cell(row=3, column=6).value, "24412000000123456791")

        ds = wb["发票明细"]
        self.assertEqual(ds.max_row, 4)  # 1 行表头 + 3 张发票
        self.assertEqual(ds["A1"].value, "清单行号")
        self.assertEqual(ds["A2"].value, 2)
        self.assertEqual(ds["J1"].value, "PDF文件")
        self.assertEqual(ds.freeze_panes, "A2")
        wb.close()

    def test_pdf_header_override_for_export_without_pdf(self):
        """只回填不打包：列头标注路径语义，值仍是库内相对路径。"""
        confirmed = _confirmed()
        ids, by_row = matching.normalize_confirmed(confirmed)
        detail = matching.build_detail_rows(confirmed, by_row, _invoice_rows())
        out = matching.generate_filled_xlsx(
            _template_bytes(), {"invoice_no": 5}, confirmed, detail_rows=detail,
            pdf_header="PDF文件（库内路径·未打包）")
        wb = load_workbook(io.BytesIO(out))
        ds = wb["发票明细"]
        self.assertEqual(ds["J1"].value, "PDF文件（库内路径·未打包）")
        self.assertEqual(ds["J2"].value, "102.pdf")
        wb.close()

    def test_multiline_nos_sorted_and_deduped(self):
        out = matching.generate_filled_xlsx(
            _template_bytes(), {"invoice_no": 5},
            [{"row_idx": 2, "invoice_no": "INV_B、INV_A;INV_A"}])
        wb = load_workbook(io.BytesIO(out))
        self.assertEqual(wb.active.cell(row=2, column=6).value, "INV_A\nINV_B")
        wb.close()

    def test_existing_detail_sheet_not_overwritten(self):
        confirmed = _confirmed()
        ids, by_row = matching.normalize_confirmed(confirmed)
        detail = matching.build_detail_rows(confirmed, by_row, _invoice_rows())
        out = matching.generate_filled_xlsx(
            _template_bytes(with_detail_sheet=True), {"invoice_no": 5},
            confirmed, detail_rows=detail)
        wb = load_workbook(io.BytesIO(out))
        self.assertEqual(wb["发票明细"]["A1"].value, "原有内容")
        self.assertIn("发票明细_2", wb.sheetnames)
        self.assertEqual(wb["发票明细_2"].max_row, 4)
        wb.close()

    def test_no_detail_rows_keeps_legacy_behaviour(self):
        out = matching.generate_filled_xlsx(
            _template_bytes(), {"invoice_no": 5},
            [{"row_idx": 2, "invoice_no": "INV1"}])
        wb = load_workbook(io.BytesIO(out))
        self.assertEqual(wb.sheetnames, ["Sheet1"])
        self.assertEqual(wb.active.cell(row=2, column=6).value, "INV1")
        wb.close()


class OneToManyResultTest(unittest.TestCase):
    def test_invoice_nos_and_ids_same_order(self):
        rows = [{"row_idx": 2, "date": datetime(2026, 7, 10),
                 "buyer": "南沙友谊", "amount": 1262831.61}]
        candidates = [
            {"id": 1, "buyer": "南沙友谊", "amount": 1259925.57,
             "invoice_no": "INV_Z", "invoice_date": "2026-07-29"},
            {"id": 2, "buyer": "南沙友谊", "amount": 2906.04,
             "invoice_no": "INV_A", "invoice_date": "2026-07-29"},
        ]
        matched = matching.match_one_to_many(rows, candidates, matching.MatchConfig(date_range_days=30))
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["invoice_no"], "INV_A\nINV_Z")
        self.assertEqual(matched[0]["invoice_ids"], [2, 1])
        self.assertNotIn("invoice_id", matched[0])


if __name__ == "__main__":
    unittest.main()
