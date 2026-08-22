"""
Agnes 多模态 OCR —— 云端发票识别兜底模块。

替代本地 Tesseract，将扫描件 PDF 渲染为图片后调用 Agnes 多模态 API 识别，
返回结构化的发票字段 dict。适用于无 Tesseract 环境或纯图片格式发票。

环境变量配置（在 engine.py 启动前设置，或自动从 .env 加载）：
    AGNES_API_KEY         Agnes API 密钥（必填）
    AGNES_API_URL         Agnes API 端点 URL（可选，默认见下方）
    AGNES_MODEL           模型名称（可选，默认见下方）
    AGNES_TIMEOUT         请求超时秒数（可选，默认 60）
    AGNES_MAX_RETRIES     失败重试次数（可选，默认 1）
"""
from dotenv import load_dotenv
load_dotenv()
import base64
import io
import json
import os
import logging
import time
from typing import Optional

import requests

log = logging.getLogger(__name__)

# ============================================================ 配置
AGNES_API_URL = os.environ.get(
    "AGNES_API_URL",
    "https://apihub.agnes-ai.com/v1/chat/completions",
)
AGNES_MODEL = os.environ.get("AGNES_MODEL", "agnes-2.5-flash")
AGNES_API_KEY = os.environ.get("AGNES_API_KEY", "")
AGNES_DPI = int(os.environ.get("AGNES_DPI", "200"))
AGNES_TIMEOUT_SEC = int(os.environ.get("AGNES_TIMEOUT", "60"))
AGNES_MAX_RETRIES = int(os.environ.get("AGNES_MAX_RETRIES", "2"))  # 失败重试次数（不含首次）
AGNES_RPM_LIMIT = int(os.environ.get("AGNES_RPM_LIMIT", "30"))      # 每分钟最大调用次数

# ============================================================ 滑动窗口 RPM 限流
# 模块级调用时间戳记录，线程不安全但单进程批处理够用。
# 生产多账号并发场景建议改 DB 或 Redis 计数器。
_call_timestamps: list[float] = []
_call_lock = None  # 延迟初始化，避免非多线程环境导入 threading 开销


def _get_call_lock():
    global _call_lock
    if _call_lock is None:
        import threading
        _call_lock = threading.Lock()
    return _call_lock


def _wait_for_rpm_slot():
    """在滑动窗口内等待，直到下一分钟窗口内的调用数低于限制。"""
    with _get_call_lock():
        now = time.time()
        window_start = now - 60.0
        # 清理窗口外的旧时间戳
        while _call_timestamps and _call_timestamps[0] < window_start:
            _call_timestamps.pop(0)
        if len(_call_timestamps) >= AGNES_RPM_LIMIT:
            # 最老的时间戳 + 60s 才是下一个可用槽位
            oldest = _call_timestamps[0]
            wait_sec = 60.0 - (now - oldest)
            if wait_sec > 0:
                log.warning(f"[AgnesOCR] 已达 RPM {AGNES_RPM_LIMIT} 限制，等待 {wait_sec:.1f}s")
                time.sleep(wait_sec)
                # 等待后再次清理
                now = time.time()
                window_start = now - 60.0
                while _call_timestamps and _call_timestamps[0] < window_start:
                    _call_timestamps.pop(0)
        # 记录本次调用
        _call_timestamps.append(time.time())

# 发票字段 JSON schema 描述，用于 prompt 引导模型输出结构化结果
_INV_PROMPT_TEMPLATE = """你是一名专业的发票识别助手。请仔细查看这张中国增值税电子发票图片，
提取以下字段并以 JSON 格式输出（仅输出 JSON，不要有其他内容）：

{{
  "invoice_no": "发票号码（15-20位数字）",
  "invoice_date": "开票日期，格式 YYYY年MM月DD日",
  "buyer_name": "购买方名称",
  "buyer_tax_id": "购买方统一社会信用代码/纳税人识别号（18位）",
  "seller_name": "销售方名称",
  "seller_tax_id": "销售方统一社会信用代码/纳税人识别号（18位）",
  "amount": 金额（数字，不含税），
  "tax_amount": 税额（数字），
  "total_amount": "价税合计小写（含¥符号）",
  "total_amount_cn": "价税合计大写",
  "tax_rate": "税率（如 6%）",
  "item_name": "项目名称",
  "remark": "备注内容",
  "issuer": "开票人"
}}

如果某个字段在图片中找不到，对应值设为空字符串或 null。"""

# 用于 extract_text_from_pdf 的纯文本 prompt（兼容原有接口）
_TEXT_PROMPT_TEMPLATE = """请提取这张图片中的所有文字内容，按原始排版顺序输出纯文本，
不要添加任何额外说明或格式标记。"""


def is_available() -> bool:
    """检查 Agnes OCR 是否可用（需要 API Key）。"""
    return bool(AGNES_API_KEY)


def _render_pdf_to_images(pdf_path: str, dpi: int = 200) -> list[str]:
    """将 PDF 各页渲染为 base64 编码的 PNG 图片列表。

    返回 base64 字符串列表，每个元素对应一页。
    任何单页渲染失败都会跳过该页而非中断整个流程。
    """
    try:
        import fitz  # PyMuPDF，项目已有依赖
    except ImportError:
        log.warning("[AgnesOCR] PyMuPDF 未安装，无法渲染 PDF 图片")
        return []

    images_b64 = []
    doc = None
    try:
        doc = fitz.open(pdf_path)
        for page_num in range(doc.page_count):
            try:
                page = doc[page_num]
                pix = page.get_pixmap(dpi=dpi)
                img_bytes = pix.tobytes("png")
                b64 = base64.b64encode(img_bytes).decode("utf-8")
                images_b64.append(b64)
            except Exception as e:
                log.warning(f"[AgnesOCR] 第 {page_num + 1} 页渲染失败: {e}")
    finally:
        if doc:
            try:
                doc.close()
            except Exception:
                pass
    return images_b64


def _call_agnes_api(messages: list[dict], b64_images: list[str]) -> str:
    """调用 Agnes 多模态 API，返回文本响应。

    支持最多 AGNES_MAX_RETRIES 次重试（仅网络错误时重试）。
    """
    if not is_available():
        raise RuntimeError("[AgnesOCR] AGNES_API_KEY 未设置，跳过云端 OCR")

    payload = {
        "model": AGNES_MODEL,
        "messages": messages,
        "temperature": 0.1,  # 低温度确保字段提取稳定
    }
    headers = {
        "Authorization": f"Bearer {AGNES_API_KEY}",
        "Content-Type": "application/json",
    }

    # 将图片附加到消息中（OpenAI 兼容格式）
    # content 可能是字符串或列表，统一转为列表再 append
    last_msg = payload["messages"][-1]
    if isinstance(last_msg.get("content"), str):
        last_msg["content"] = [{"type": "text", "text": last_msg["content"]}]
    for b64_img in b64_images:
        last_msg["content"].append({
            "type": "image_url",
            "image_url": {"url": f"data:image/png;base64,{b64_img}"},
        })

    last_error = None
    for attempt in range(1 + AGNES_MAX_RETRIES):
        try:
            # 每次请求前检查 RPM 限制并等待
            _wait_for_rpm_slot()
            resp = requests.post(
                AGNES_API_URL,
                json=payload,
                headers=headers,
                timeout=AGNES_TIMEOUT_SEC,
            )
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"]
        except requests.HTTPError as e:
            # 429 Too Many Requests → 指数退避后重试（不消耗 RPM 槽位）
            if e.response is not None and e.response.status_code == 429:
                wait = min(2 ** (attempt + 1), 60)  # 2s/4s/8s... 封顶 60s
                log.warning(f"[AgnesOCR] 429 限流，等待 {wait}s 后第 {attempt + 2} 次重试")
                time.sleep(wait)
                continue
            last_error = e
            if attempt < AGNES_MAX_RETRIES:
                log.warning(f"[AgnesOCR] HTTP 错误 {e.response.status_code if e.response else '?'}, 重试中...")
            else:
                log.warning(f"[AgnesOCR] 调用 Agnes API 失败（已重试 {AGNES_MAX_RETRIES} 次）: {e}")
        except (requests.RequestException, KeyError, IndexError) as e:
            last_error = e
            if attempt < AGNES_MAX_RETRIES:
                wait = min(2 ** (attempt + 1), 30)
                log.warning(f"[AgnesOCR] 第 {attempt + 1} 次调用失败 ({e})，{wait}s 后退避重试...")
                time.sleep(wait)
            else:
                log.warning(f"[AgnesOCR] 调用 Agnes API 失败（已重试 {AGNES_MAX_RETRIES} 次）: {e}")
    raise RuntimeError(f"[AgnesOCR] 所有重试均失败: {last_error}")


def ocr_invoice_to_dict(pdf_path: str) -> dict:
    """对扫描件 PDF 做 OCR，返回发票字段 dict。

    与 engine.py 中 parse_pdf_to_invoice 返回的 dict 格式一致，
    可直接用于后续的字段合并逻辑。
    """
    b64_images = _render_pdf_to_images(pdf_path, dpi=AGNES_DPI)
    if not b64_images:
        return {}

    messages = [{"role": "user", "content": _INV_PROMPT_TEMPLATE}]
    try:
        text = _call_agnes_api(messages, b64_images)
    except RuntimeError as e:
        log.warning(f"[AgnesOCR] {os.path.basename(pdf_path)}: {e}")
        return {}

    # 解析模型返回的 JSON
    return _parse_agnes_response(text, pdf_path)


def ocr_text_from_pdf(pdf_path: str) -> str:
    """对扫描件 PDF 做 OCR，返回纯文本（兼容 extract_text_from_pdf 的返回值）。

    用于 engine.py 中已有文本层提取失败时的兜底。
    """
    b64_images = _render_pdf_to_images(pdf_path, dpi=AGNES_DPI)
    if not b64_images:
        return ""

    messages = [{"role": "user", "content": _TEXT_PROMPT_TEMPLATE}]
    try:
        text = _call_agnes_api(messages, b64_images)
    except RuntimeError as e:
        log.warning(f"[AgnesOCR] {os.path.basename(pdf_path)}: {e}")
        return ""
    return text


def _parse_agnes_response(raw_text: str, pdf_path: str) -> dict:
    """解析 Agnes API 返回的 JSON 字符串为发票字段 dict。"""
    # 尝试从返回文本中提取 JSON（模型可能包在 markdown code block 中）
    import re
    json_match = re.search(r"\{[\s\S]*\}", raw_text)
    if not json_match:
        log.warning(f"[AgnesOCR] 无法从响应中提取 JSON: {raw_text[:200]}")
        return {}

    try:
        data = json.loads(json_match.group(0))
    except json.JSONDecodeError as e:
        log.warning(f"[AgnesOCR] JSON 解析失败: {e}, raw: {raw_text[:200]}")
        return {}

    return {
        "invoice_no": (data.get("invoice_no") or "").strip(),
        "invoice_date": (data.get("invoice_date") or "").strip(),
        "buyer": (data.get("buyer_name") or "").strip(),
        "buyer_tax": (data.get("buyer_tax_id") or "").strip(),
        "seller": (data.get("seller_name") or "").strip(),
        "seller_tax_id": (data.get("seller_tax_id") or "").strip(),
        "amount": data.get("amount"),
        "tax_amount": data.get("tax_amount"),
        "total_amount": (data.get("total_amount") or "").strip(),
        "total_amount_cn": (data.get("total_amount_cn") or "").strip(),
        "tax_rate": (data.get("tax_rate") or "").strip(),
        "item_name": (data.get("item_name") or "").strip(),
        "remark": (data.get("remark") or "").strip(),
        "issuer": (data.get("issuer") or "").strip(),
        "_source": "agnes_ocr",
    }


# ============================================================ 测试入口
if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("用法: python ocr_agnes.py <pdf_path>")
        print("需先设置环境变量: export AGNES_API_KEY=your_key")
        sys.exit(1)
    pdf_path = sys.argv[1]
    result = ocr_invoice_to_dict(pdf_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))
