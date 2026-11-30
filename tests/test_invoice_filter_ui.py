"""
发票台账筛选触发与选中状态的源码守护测试。

项目没有前端 JS 测试基建，这里用零依赖源码断言锁住本次修复的关键行为：
  1. 搜索框/日期框不再自动触发筛选；
  2. appliedFilters 是 load() 的唯一筛选来源，未提交草稿不会泄漏到翻页/排序；
  3. 查询/回车统一走 doSearch()，提交时清空勾选与旧导出提示；
  4. 重置走同一入口，启动时在 initCrumb() 之后初始化快照。
"""

import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML_PATH = os.path.join(ROOT, "web", "invoices.html")

with open(HTML_PATH, encoding="utf-8") as f:
    HTML = f.read()


def _func_body(name):
    """按花括号配对取出具名函数的函数体（本文件相关函数体不含模板字符串花括号）。"""
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", HTML)
    if not m:
        return None
    depth = 1
    i = m.end()
    while i < len(HTML) and depth:
        if HTML[i] == "{":
            depth += 1
        elif HTML[i] == "}":
            depth -= 1
        i += 1
    return HTML[m.end():i - 1] if depth == 0 else None


class InvoiceFilterUiTest(unittest.TestCase):
    def test_no_auto_filter_listeners(self):
        """输入防抖与日期 change 自动刷新都已移除。"""
        for token in (
            "_sbTimer",
            "_qEl.addEventListener('input'",
            "getElementById('f_from').addEventListener('change'",
            "getElementById('f_to').addEventListener('change'",
        ):
            self.assertNotIn(token, HTML, f"不应再出现自动筛选代码: {token}")

    def test_applied_filters_is_the_only_source(self):
        """load() 只读已应用快照；currentFilters() 不再读 DOM 草稿。"""
        self.assertIn("let appliedFilters =", HTML)
        self.assertIsNotNone(_func_body("readFilterInputs"))

        cf = _func_body("currentFilters")
        self.assertIsNotNone(cf)
        self.assertIn("appliedFilters", cf)
        self.assertNotIn("getElementById", cf)

        load = _func_body("load")
        self.assertIsNotNone(load)
        self.assertIn("stripEmpty(currentFilters())", load)

    def test_do_search_commits_and_clears_stale_state(self):
        """查询提交：应用草稿、清空勾选、清掉旧导出提示、回到第 1 页。"""
        body = _func_body("doSearch")
        self.assertIsNotNone(body)
        for token in (
            "appliedFilters = readFilterInputs()",
            "selectedIds.clear()",
            "setExp('')",
            "syncSel()",
            "resetPageAndLoad()",
        ):
            self.assertIn(token, body, f"doSearch() 缺少: {token}")

        # 按钮和回车共用同一提交入口
        self.assertIn('onclick="doSearch()"', HTML)
        self.assertIn("if(e.key==='Enter'){ e.preventDefault(); doSearch(); }", HTML)

    def test_reset_uses_same_entry(self):
        """重置清空控件后走同一提交入口。"""
        body = _func_body("resetFilters")
        self.assertIsNotNone(body)
        self.assertIn("['f_q','f_from','f_to']", body)
        self.assertIn("doSearch()", body)

    def test_snapshot_initialized_after_crumb(self):
        """公司下钻的 company_id 由 initCrumb() 注入，快照必须在其后初始化。"""
        crumb_pos = HTML.index("initCrumb();")
        init_pos = HTML.index("appliedFilters = readFilterInputs();", crumb_pos)
        self.assertGreater(init_pos, crumb_pos)


if __name__ == "__main__":
    unittest.main()
