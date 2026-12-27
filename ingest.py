#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ingest.py —— 对读台统一入库层

把任意输入（URL / 本地 HTML / PDF / TXT / MD）解析成统一的 Doc 结构：

    Doc = {
        "title": str,
        "url": str,          # 无则空
        "fetched_at": str,   # ISO 8601
        "sha256": str,       # 全文 sha256（证据可复算）
        "chars": int,
        "blocks": [          # 段落级切片，每块带全局 char span
            {"id": 0, "page": -1, "char_start": 0, "char_end": 5, "text": "..."},
        ],
    }

设计原则：
- 所有下游（claims / align / diff / attribute / report）只依赖 Doc，不关心来源格式。
- PDF 用 PyMuPDF 逐页提取并保留页码；HTML 去标签；TXT/MD 直接读。
- 只用标准库 + 可选 pymupdf，无网络时 URL 抓取优雅降级并给出可读报错。
"""

import hashlib
import os
import re
import ssl
import sys
import urllib.request
from datetime import datetime, timezone

try:
    import pymupdf  # type: ignore
    HAS_PYMUPDF = True
except ImportError:
    HAS_PYMUPDF = False


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _strip_html(html: str) -> str:
    """去脚本/样式/注释/标签，保留段落换行结构。"""
    html = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    html = re.sub(r"<style[\s\S]*?</style>", " ", html, flags=re.I)
    html = re.sub(r"<!--[\s\S]*?-->", " ", html)
    # 块级标签转成换行，尽量保留段落边界
    html = re.sub(r"(?i)<(p|div|br|li|tr|h[1-6]|section|article)\b[^>]*>", "\n", html)
    html = re.sub(r"<[^>]+>", " ", html)
    html = (html.replace("&nbsp;", " ").replace("&amp;", "&")
                .replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').replace("&#39;", "'"))
    html = re.sub(r"[ \t]+", " ", html)
    html = re.sub(r"\n\s*\n+", "\n", html)
    return html.strip()


def _title_from_html(html: str) -> str:
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def _split_blocks(text: str, page: int = -1) -> list:
    """按句号/换行切成段落块，计算全局 char span（以 text 整体为基准）。"""
    blocks = []
    parts = re.split(r"(?<=[。！？；\n])", text)
    pos = 0
    for p in parts:
        if not p.strip():
            pos += len(p)
            continue
        blocks.append({"id": len(blocks), "page": page,
                       "char_start": pos, "char_end": pos + len(p),
                       "text": p})
        pos += len(p)
    return blocks


def _fetch_url(url: str):
    """抓取 URL，返回 (content_bytes, content_type)。自签名证书兜底，超时 40s。"""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (duidutai/0.2)"})
    resp = urllib.request.urlopen(req, timeout=40, context=ctx)
    ctype = resp.headers.get("Content-Type", "")
    return resp.read(), ctype


def _decode_bytes(raw: bytes, hint_charset: str = "") -> str:
    """按 hint 或常见编码顺序解码，避免 GBK 乱码。"""
    hint = hint_charset.lower()
    candidates = []
    if hint:
        candidates.append(hint)
    candidates += ["utf-8", "gb18030", "gbk", "big5", "latin-1"]
    for enc in candidates:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _charset_from_ctype(ctype: str) -> str:
    m = re.search(r"charset=([\w\-]+)", ctype, re.I)
    return m.group(1) if m else ""


def ingest(path_or_url: str) -> dict:
    """统一入口：本地文件或 URL → Doc。"""
    if re.match(r"^https?://", path_or_url, re.I):
        return _ingest_url(path_or_url)

    if not os.path.exists(path_or_url):
        raise FileNotFoundError(f"文件不存在：{path_or_url}")

    ext = os.path.splitext(path_or_url)[1].lower()
    if ext == ".pdf":
        return _ingest_pdf(path_or_url)
    raw = open(path_or_url, "rb").read()
    text = _decode_bytes(raw)
    if ext in (".html", ".htm"):
        title = _title_from_html(text)
        text = _strip_html(text)
    else:
        title = os.path.basename(path_or_url)

    doc = {
        "title": title,
        "url": "",
        "fetched_at": _now(),
        "sha256": _sha256(text),
        "chars": len(text),
        "blocks": _split_blocks(text),
    }
    return doc


def _ingest_pdf(path: str) -> dict:
    if not HAS_PYMUPDF:
        raise RuntimeError("解析 PDF 需要 pymupdf：pip install pymupdf")
    doc = pymupdf.open(path)
    title = doc.metadata.get("title") or os.path.basename(path)
    full_parts = []
    blocks = []
    offset = 0
    for pno in range(doc.page_count):
        page = doc[pno]
        ptext = page.get_text()
        full_parts.append(ptext)
        for b in _split_blocks(ptext, page=pno):
            b["char_start"] += offset
            b["char_end"] += offset
            blocks.append(b)
        offset += len(ptext) + 1  # 页间换行
    text = "\n".join(full_parts)
    return {
        "title": title,
        "url": "",
        "fetched_at": _now(),
        "sha256": _sha256(text),
        "chars": len(text),
        "blocks": blocks,
    }


def _ingest_url(url: str) -> dict:
    raw, ctype = _fetch_url(url)
    text = _decode_bytes(raw, _charset_from_ctype(ctype))
    title = _title_from_html(text)
    text = _strip_html(text)
    return {
        "title": title,
        "url": url,
        "fetched_at": _now(),
        "sha256": _sha256(text),
        "chars": len(text),
        "blocks": _split_blocks(text),
    }


def load_doc(path_or_url: str) -> dict:
    """带友好报错的加载（供流水线内部调用）。"""
    try:
        return ingest(path_or_url)
    except Exception as e:
        print(f"[ingest] 无法读取 {path_or_url}: {type(e).__name__}: {e}", file=sys.stderr)
        raise


def main():
    if len(sys.argv) < 2:
        sys.exit("用法：python ingest.py <文件|URL> [--json out.json]")
    src = sys.argv[1]
    doc = ingest(src)
    payload = __import__("json").dumps(
        {"title": doc["title"], "url": doc["url"], "fetched_at": doc["fetched_at"],
         "sha256": doc["sha256"], "chars": doc["chars"], "n_blocks": len(doc["blocks"])},
        ensure_ascii=False, indent=2)
    print(payload)


if __name__ == "__main__":
    main()
