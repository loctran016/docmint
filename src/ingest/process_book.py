#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pymupdf",
#     "pillow",
#     "google-genai",
#     "python-dotenv",
#     "pyspellchecker",
# ]
# ///
"""
Chuyển PDF scan sách y khoa tiếng Việt thành Markdown bằng Gemini (Google AI Studio).

Mỗi lần xử lý MỘT HOẶC VÀI trang (--pages-per-req): render ảnh (PyMuPDF) -> tăng tương phản (Pillow)
-> gửi Gemini (mỗi trang một ảnh JPEG riêng) -> lưu ngay từng trang thành file p00001.md -> giải phóng RAM.
Tiến độ lưu theo từng trang nên bị ngắt hoặc hết quota ngày thì chạy lại sẽ làm tiếp.

Nhiều key x nhiều model:
  - GEMINI_API_KEYS=key1,key2,key3 (mỗi key nên thuộc một Project khác nhau, vì quota tính theo Project)
  - GEMINI_MODEL=modelA,modelB,modelC
  Script tạo các cặp (key, model) và đi theo vòng xoay hai chiều (ping-pong) 0->1->...->N->N->...->1->0.
  Một cặp lỗi liên tiếp --switch-after lần thì nhảy sang cặp kế.
  Máy chủ quá tải (503/504 "high demand") thì model đó nghỉ --peak-wait giây (mặc định 5 phút) và script
  chuyển sang model khác còn quota; nếu mọi model đều quá tải thì chờ đủ 5 phút rồi thử lại.
  Gemini từ chối chép một trang (RECITATION, nghi trùng văn bản có bản quyền) thì chỉ trang đó được thử lại
  bằng model KHÁC (model cũ không bị phạt nghỉ); model thứ hai cũng từ chối thì ghi nhận thất bại, chạy lại sau.
  Hết quota ngày thì cặp đó nghỉ --cooldown giây (mặc định 15 phút) rồi được thử lại để vét "soft limit";
  báo hết quota ngày 3 lần liên tiếp thì khóa cứng đến hết hôm nay. Chỉ khi MỌI cặp đều khóa cứng mới dừng (exit 0).

Key trả phí (chốt chặn cuối): đặt GEMINI_PAID_API_KEY và chạy với --allow-paid. Chỉ dùng khi MỌI cặp miễn phí đã
khóa cứng vì hết quota ngày; tối đa --paid-max-pages trang mỗi lần chạy; cuối phiên in số trang/token đã dùng.
Flash-Lite luôn chạy --lite-pages trang/request (mặc định 1). Mỗi trang ghi lại model đã chép (sources.json);
--redo-models modelA,modelB làm lại riêng các trang do model đó chép (khi quota model tốt hơn đã hồi).
Trang chụp thiếu sáng được tăng tương phản mạnh hơn tự động (--dark-threshold, 0 = tắt) và ưu tiên chạy bằng
model mạnh (3.8-flash, 3.6-flash); trang sáng ưu tiên 2 model Flash-Lite 500 RPD/key (3.1, 3.5), rồi mới tới model mạnh.
Sau khi gộp file (và khi script nghỉ chờ quota lâu) có bước kiểm tra chất lượng OFFLINE, không dùng AI: trang ngắn
bất thường, lặp dòng, nhiều [không rõ], chính tả Anh - Việt (kèm medical_terms.txt). Chỉ in cảnh báo ra log và lưu
vào mục _warnings của sources.json. Tắt bằng --no-quality; --merge-only chạy lại riêng bước này mà không gọi API.

Trang sáng CHỈ dùng Flash-Lite (xoay giữa các model và key Flash-Lite, kể cả khi quá tải), trừ khi: (1) RECITATION vẫn còn
sau 2 lần thử lại trên Flash-Lite, hoặc (2) mọi Flash-Lite của mọi key đã khóa cứng. Trang tối ưu tiên model mạnh.
API: dùng v1 cho model ổn định, v1beta chỉ cho model preview, Gemma, gemini-3-flash, gemini-2.5-flash-lite.
RECITATION (luồng thống nhất, giống nhau ở mọi model và key): (1) nhóm nhiều trang thì tách thành 1 trang/request;
(2) MỘT lần nhánh fallback trên Gemini: ảnh biến đổi nhẹ (xoay -0,4 độ, crop 2px, xoay 0,8 độ) + chèn [§] sau mỗi 4-5 từ,
rồi xóa [§] sau khi nhận; (3) vẫn bị từ chối và có GROQ_API_KEYS thì gửi ảnh gốc sang Groq Vision (mặc định qwen/qwen3.8-27b, đổi bằng
GROQ_MODELS), ghi nguồn groq/... và liệt kê các trang đó (_recitation_groq_fallback trong sources.json); nếu vẫn không
được thì báo "chưa chép được".
Trang chưa xong vì lỗi tạm thời / quá tải được làm lại nhiều vòng (--retry-rounds, --retry-wait) cho tới khi xong,
hết quota ngày, hoặc chạm --max-runtime.
Model Gemma được gộp system prompt vào lời nhắn nếu API không nhận system_instruction.

Gộp trang: --pages-per-req 2 gửi 2 ảnh rời trong 1 request (tiết kiệm RPD). Nếu Gemini trả thiếu/sai thẻ
<<<PAGE_xxxxx>>> hoặc bị cắt (MAX_TOKENS) thì tự chạy lại từng trang một.

Sửa dữ liệu cũ không cần PDF/API:
    uv run src/ingest/process_book.py --fix-existing --out workspace/output_md/
    uv run src/ingest/process_book.py --fix-existing --dry-run --book "Da-lieu"
    uv run src/ingest/process_book.py --fix-existing --no-backup --split
    uv run src/ingest/process_book.py --fix-existing --no-heading-fix

Giới hạn thời gian: --max-runtime 20400 (giây) dừng êm, gộp file rồi thoát exit 0 (dùng cho GitHub Actions).

Cách dùng (thường chạy qua menu -> [15]):
    uv run process_book.py                       # mọi PDF trong input_pdfs/
    uv run process_book.py "đường/dẫn/thư_mục"   # hoặc một hay nhiều file/thư mục PDF; chấp nhận cả C:\\...
    uv run process_book.py "C:\\...\\a.pdf" "C:\\...\\b.pdf"  # có thể kéo thả nhiều file cùng lúc
    uv run process_book.py --test                # thử 3 trang đầu của sách đầu tiên, in ra màn hình, không lưu
    uv run process_book.py --test --pages 12     # thử riêng trang 12
    uv run process_book.py --test --pages 1      # thử trang 1, lưu ảnh đã xử lý trong output_md/.debug/
    uv run process_book.py --split               # chia mỗi sách thành nhiều file theo chương (H1)
    uv run process_book.py --list-models         # xem model nào dùng được với key của bạn
    uv run process_book.py --pages-per-req 3     # gộp 3 trang mỗi request (1, 2 hoặc 3)
    uv run process_book.py --keys k1,k2          # nhiều key (hoặc GEMINI_API_KEYS trong .env)
    uv run process_book.py --max-runtime 20400   # tối đa 5 giờ 40 phút
    uv run process_book.py --peak-wait 600       # quá tải thì chờ 10 phút thay vì 5 phút
    uv run process_book.py --timeout 60 --switch-after 1   # chuyển cặp ngay sau lỗi đầu tiên

API key: GEMINI_API_KEYS (nhiều key, cách nhau dấu phẩy) hoặc GEMINI_API_KEY trong file .env / biến môi trường.
"""
from __future__ import annotations
import sys
from pathlib import Path as _Path
_DOCMINT_REPO_BOOTSTRAP = True
_DOCMINT_ROOT = next((d for d in (_Path(__file__).resolve(), *_Path(__file__).resolve().parents)
                      if (d / ".git").exists()), _Path.cwd())
if str(_DOCMINT_ROOT) not in sys.path:
    sys.path.insert(0, str(_DOCMINT_ROOT))

import argparse
import gc
import io
import json
import os
import random
import re
import shutil
import statistics
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

# In tiếng Việt và ký hiệu an toàn trên Windows (kể cả khi đầu ra bị chuyển hướng)
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

try:
    import pymupdf as fitz  # tên mới của PyMuPDF
except ImportError:  # bản cũ
    import fitz

from google import genai
from google.genai import errors, types
from PIL import Image, ImageEnhance, ImageOps, ImageStat

from src.core import groq_client  # dự phòng RECITATION qua Groq Vision (cùng thư mục)
from src.core.pdf_utils import PDFError, open_pdf, log_pdf_error
from src.core import quality_check  # kiểm tra chất lượng offline (cùng thư mục)
from src.core.ai_client import parse_list, priority_process_models

# ----------------------------------------------------------------------------
# Cấu hình mặc định (đổi bằng tham số dòng lệnh hoặc biến môi trường / .env)
# ----------------------------------------------------------------------------
from src.core import common

BASE = common.ROOT_DIR
DEFAULT_IN = common.DEFAULT_INPUT_PDFS
DEFAULT_OUT = common.DEFAULT_OUTPUT_MD

# Tên model có thể đổi theo thời gian: kiểm tra bằng --list-models.
# Có thể ghi nhiều model, cách nhau dấu phẩy. Mỗi (key, model) có quota riêng; model không tồn tại thì bị bỏ qua.
# Thứ tự ưu tiên (theo bảng quota gói miễn phí): Flash chất lượng cao 20 RPD/key, rồi Flash-Lite 500 RPD/key.
# Model quota 0 hoặc đã ngừng cho tài khoản mới (2 Flash, 2.5 Flash/Flash-Lite, 2.5 Pro, 3.1 Pro) cố ý không đưa vào.
DEFAULT_MODEL = ("gemini-3.8-flash,gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite,"
                 "gemini-3-flash-preview,gemma-4-31b-it")
API_STABLE = "v1"        # các model ổn định
API_BETA = "v1beta"      # model preview và Gemma chỉ chạy được trên v1beta
BETA_MODELS = {"gemini-3-flash", "gemini-2.5-flash-lite"}


def needs_beta(model: str) -> bool:
    m = model.lower()
    return "preview" in m or m.startswith("gemma") or m in BETA_MODELS
MODEL_ALIASES = {"gemini-3-flash-preview": "gemini-3-flash"}  # báo 404 thì thử tên này trước khi bỏ model
RETRYABLE = {"transient", "overload", "empty", ""}  # lý do thất bại đáng thử lại trong cùng lần chạy
# Định tuyến theo độ sáng trang: trang tối ưu tiên STRONG, trang sáng ưu tiên BULK (500 RPD/key), phần còn lại theo thứ tự đã ghi
STRONG_MODELS = ("gemini-3.8-flash", "gemini-3.6-flash")
BULK_MODELS = ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite")
DEFAULT_DELAY = 6.0      # giây giữa hai request (REQUEST_DELAY)
DEFAULT_TIMEOUT = 180.0  # giây tối đa chờ MỖI lần gọi Gemini (REQUEST_TIMEOUT); quá hạn coi là lỗi tạm thời
DEFAULT_SWITCH_AFTER = 2  # số lần lỗi liên tiếp trên một cặp thì chuyển sang cặp kế
DEFAULT_DPI = 250
DEFAULT_CONTRAST = 1.2   # 1.0 = không đổi
DEFAULT_RETRIES = 6      # số lần thử lại khi bị 429 theo phút / lỗi mạng (khi không còn cặp nào để chuyển)
DEFAULT_PAGES_PER_REQ = 2
DEFAULT_COOLDOWN = 900.0  # giây nghỉ của một cặp sau khi báo hết quota ngày (15 phút)
HARD_AFTER = 3            # báo hết quota ngày liên tiếp ngần này lần thì khóa cứng trong ngày
DEFAULT_PEAK_WAIT = 300.0  # giây một model nghỉ khi máy chủ báo quá tải (high demand)
DEFAULT_PEAK_RETRIES = 6   # số đợt quá tải liên tiếp cho MỘT request trước khi bỏ qua trang đó (tránh kẹt vô hạn)

DEFAULT_LITE_PAGES = 1     # Flash-Lite: số trang tối đa mỗi request (1 trang an toàn nhất, request còn thừa)
DEFAULT_PAID_MODEL = "gemini-3.1-flash-lite"
DEFAULT_PAID_MAX_PAGES = 300  # trần số trang được phép dùng key trả phí trong MỘT lần chạy
DEFAULT_RETRY_WAIT = 120.0  # giây chờ giữa các vòng thử lại trang chưa xong (nhân với số vòng, tối đa 600)
DEFAULT_PAID_DELAY = 1.0   # giây nghỉ giữa hai request khi dùng key trả phí (không bị giới hạn 5-15 RPM)
DARK_MEAN = 150            # độ sáng trung bình (0-255) dưới mức này coi là trang chụp thiếu sáng
DEFAULT_WM_WHITE = 190
DEFAULT_WATERMARK_PATTERNS = ("Y THƯ QUÁN", "TÀI LIỆU ÔN THI NỘI TRÚ",
                              "TÀI LIỆU ÔN THI NỘI TRÚ - SAU ĐẠI HỌC")

SENTINEL = "<<TRANG_TRONG>>"
TEMPERATURES = [0.1, 0.3, 0.5]  # lần đầu 0.1; chỉ tăng nếu Gemini trả về rỗng
from src.core.prompts import render_prompt


SYSTEM_PROMPT = render_prompt("process_book_ocr")
INJECT_TEXT = render_prompt("process_book_inject")


# ----------------------------------------------------------------------------
# Tiện ích chung
# ----------------------------------------------------------------------------
class QuotaExhausted(Exception):
    """Mọi cặp (key, model) đều đã khóa cứng vì hết quota ngày."""


class FatalError(Exception):
    """Lỗi không thể tự khắc phục (sai key, sai tên model... ở MỌI cặp)."""


class RuntimeLimit(Exception):
    """Chạm giới hạn thời gian --max-runtime."""


def log(msg: str = "") -> None:
    print(msg, flush=True)


def one_line(s: str, n: int = 300) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


to_wsl_path = common.to_wsl_path


def natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def safe_filename(s: str, max_len: int = 80) -> str:
    s = nfc(s)
    s = re.sub(r'[#^\[\]|:/\\?*"<>\x00-\x1f]', " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s[:max_len].strip(" .") or "untitled"


def book_name(pdf: Path) -> str:
    stem = nfc(pdf.stem)
    return re.sub(r"\s*[-_]\s*OCR$", "", stem, flags=re.I).strip() or stem


def base_model(source: str) -> str:
    """Tên model trong nhãn nguồn, bỏ phần ghi chú trong ngoặc: 'gemini-x (trả phí)' -> 'gemini-x'."""
    return re.sub(r"\s*\(.*?\)\s*$", "", source or "").strip()


def fmt_ranges(nums: list[int]) -> str:
    nums = sorted(nums)
    if not nums:
        return ""
    parts: list[str] = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
            continue
        parts.append(f"{start}-{prev}" if start != prev else str(start))
        start = prev = n
    parts.append(f"{start}-{prev}" if start != prev else str(start))
    return ", ".join(parts)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def parse_pages(spec: str, total: int) -> list[int]:
    if not spec:
        return list(range(1, total + 1))
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", part)
        if not m:
            raise ValueError(f"Khoảng trang không hợp lệ: '{part}' (ví dụ đúng: 1-20,25)")
        a = int(m.group(1))
        b = int(m.group(2) or a)
        if b < a:
            a, b = b, a
        out.update(range(max(a, 1), min(b, total) + 1))
    return sorted(out)


def find_pdfs(target: Path | list[Path] | tuple[Path, ...], book_filter: str | None) -> list[Path]:
    targets = [target] if isinstance(target, Path) else list(target)
    pdfs: list[Path] = []
    seen: set[str] = set()
    for item in targets:
        if item.is_file():
            candidates = [item] if item.suffix.lower() == ".pdf" else []
        elif item.is_dir():
            candidates = (
                p for p in item.iterdir()
                if p.is_file() and p.suffix.lower() == ".pdf"
            )
        else:
            candidates = []
        for path in candidates:
            identity = os.path.normcase(os.path.abspath(path))
            if identity not in seen:
                seen.add(identity)
                pdfs.append(path)
    pdfs.sort(key=lambda path: (natural_key(path), os.path.normcase(str(path))))
    if book_filter:
        key = nfc(book_filter).lower()
        pdfs = [p for p in pdfs if key in nfc(p.name).lower()]
    return pdfs


# ----------------------------------------------------------------------------
# Ảnh trang: render -> xám -> tăng tương phản -> JPEG (một trang một lần)
# ----------------------------------------------------------------------------
def enhance_image(img, contrast: float, autocontrast: bool, dark: bool,
                  wm_white: int = DEFAULT_WM_WHITE):
    """Tăng tương phản. Trang quá tối (ảnh chụp thiếu sáng) được kéo giãn mạnh hơn."""
    if autocontrast or dark:
        img = ImageOps.autocontrast(img, cutoff=2 if dark else 1)
    factor = max(contrast or 1.0, 1.3) if dark else contrast
    if factor and abs(factor - 1.0) > 1e-6:
        img = ImageEnhance.Contrast(img).enhance(factor)
    if wm_white and not dark:
        img = img.point([255 if value >= wm_white else round(value * 255 / wm_white)
                         for value in range(256)])
    return img


def render_page(doc, index0: int, dpi: int, contrast: float, autocontrast: bool,
                dark_threshold: float = DARK_MEAN, wm_white: int = DEFAULT_WM_WHITE,
                debug_path: Path | None = None) -> tuple[bytes, bool]:
    """Trả về (ảnh JPEG, trang_tối). Trang tối = độ sáng trung bình < dark_threshold (0 = không bao giờ)."""
    page = doc.load_page(index0)
    zoom = dpi / 72.0
    pix = page.get_pixmap(
        matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, alpha=False
    )
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    del pix, page
    dark = bool(dark_threshold) and ImageStat.Stat(img).mean[0] < dark_threshold
    img = enhance_image(img, contrast, autocontrast, dark, wm_white)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90, optimize=True)
    if debug_path is not None:
        debug_path.parent.mkdir(parents=True, exist_ok=True)
        debug_path.write_bytes(buf.getvalue())
    img.close()
    return buf.getvalue(), dark


def _watermark_normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", nfc(text))
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def load_watermark_patterns(path: Path | None = None) -> list[str]:
    """Nạp regex watermark; dùng danh sách mặc định nếu file cấu hình chưa tồn tại."""
    path = path or common.CONFIG_DIR / "watermark_patterns.txt"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return list(DEFAULT_WATERMARK_PATTERNS)
    except OSError as e:
        raise OSError(f"Không đọc được danh sách watermark {path}: {e}") from e
    patterns = []
    for line_number, raw_line in enumerate(lines, start=1):
        pattern = raw_line.strip()
        if not pattern or raw_line.lstrip().startswith("#"):
            continue
        try:
            re.compile(_watermark_normalize(pattern), re.IGNORECASE)
        except re.error as e:
            raise ValueError(f"Regex watermark không hợp lệ ở dòng {line_number}: {e}") from e
        patterns.append(pattern)
    return patterns


def strip_watermark_lines(text: str, patterns: list[str] | tuple[str, ...]) -> str:
    """Xóa dòng chỉ gồm watermark, giữ các dòng văn bản sách có nhắc đến cùng cụm từ."""
    compiled = [re.compile(_watermark_normalize(pattern), re.IGNORECASE) for pattern in patterns]
    kept: list[str] = []
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        normalized = _watermark_normalize(content)
        matched = False
        for pattern in compiled:
            full_match = pattern.fullmatch(normalized.strip())
            near_match = pattern.search(normalized)
            if full_match:
                matched = True
                break
            if near_match:
                alphanumeric = [char for char in normalized if char.isalnum()]
                match_count = sum(char.isalnum() for char in near_match.group())
                if alphanumeric and match_count / len(alphanumeric) >= 0.85 and len(alphanumeric) - match_count <= 4:
                    matched = True
                    break
        if not matched:
            kept.append(line)
    return "".join(kept)


def perturb_jpeg(data: bytes) -> bytes:
    """Biến đổi nhẹ cho nhánh fallback RECITATION: xoay -0,4 độ, crop 2px viền, rồi xoay 0,8 độ (nền trắng).
    Kích thước chỉ đổi vài chục pixel nên số token ảnh gần như không đổi."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:  # noqa: BLE001  (ảnh lỗi: giữ nguyên, không để việc phụ này làm hỏng lượt chạy)
        return data
    img = img.rotate(-0.4, expand=True, fillcolor=255, resample=Image.BICUBIC)
    w, h = img.size
    img = img.crop((2, 2, w - 2, h - 2))
    img = img.rotate(0.8, expand=True, fillcolor=255, resample=Image.BICUBIC)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92, optimize=True)
    img.close()
    return buf.getvalue()


def strip_markers(text: str) -> str:
    """Giữ tương thích API cũ; vệ sinh toàn bộ văn bản Markdown."""
    return sanitize_text(text)


_ZERO_WIDTH = str.maketrans("", "", "\u200b\u200c\u200d\ufeff\u00ad")
_PAGE_TAG_RE = re.compile(r"<<<\s*PAGE_\d+\s*>>>", re.IGNORECASE)
_NUMERIC_MATH_RE = re.compile(
    r"\$([0-9][0-9.,%\-]*(?:\s*(?:mg|g|kg|mm|cm|m|ml|l|°c|%))?)\$",
    re.IGNORECASE,
)


def sanitize_text(text: str) -> str:
    """Làm sạch ký tự OCR/marker theo cách idempotent, không sửa bảng hoặc khối code."""
    text = unicodedata.normalize("NFC", text.translate(_ZERO_WIDTH)).replace("\u00a0", " ")
    text = _PAGE_TAG_RE.sub("", text)
    text = _NUMERIC_MATH_RE.sub(r"\1", text)
    text = re.sub(r"(?m)^([ \t]*)\[\s*§\s*\][ \t]*", r"\1", text)
    text = re.sub(r"\[\s*§\s*\]", "", text)
    cleaned: list[str] = []
    in_code = False
    blank_count = 0
    for raw in text.splitlines():
        line = raw
        if re.match(r"^\s*(```|~~~)", line):
            in_code = not in_code
            cleaned.append(line)
            blank_count = 0
            continue
        if not in_code:
            is_table = line.lstrip().startswith("|")
            if not is_table:
                marker_count = len(re.findall(r"(?<!\S)§(?!\S)", line))
                if marker_count >= 2:
                    line = re.sub(r"(?<!\S)§(?!\S)", "", line)
                line = re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", line)
                line = re.sub(r"(?<=\S)[ \t]+([,.;:!?)\]])", r"\1", line)
                indent = re.match(r"^[ \t]*", line).group(0)
                content = line[len(indent):]
                content = re.sub(r"[ \t]{2,}", " ", content)
                line = indent + content
                line = re.sub(r"[ \t]+$", "", line)
        if not line.strip():
            blank_count += 1
            if blank_count > 2:
                continue
        else:
            blank_count = 0
        cleaned.append(line)
    return "\n".join(cleaned).strip("\n")


# ----------------------------------------------------------------------------
# Gọi Gemini, phân loại lỗi
# ----------------------------------------------------------------------------
SAFETY_OFF = [
    types.SafetySetting(category=c, threshold="BLOCK_NONE")
    for c in (
        "HARM_CATEGORY_HARASSMENT",
        "HARM_CATEGORY_HATE_SPEECH",
        "HARM_CATEGORY_SEXUALLY_EXPLICIT",
        "HARM_CATEGORY_DANGEROUS_CONTENT",
    )
]


def classify_error(e: Exception) -> tuple[str, float | None]:
    """Trả về (loại, số giây chờ gợi ý).
    Loại: daily | rate | overload | transient | badrequest | nomodel | fatal
    """
    msg = str(e)
    low = msg.lower()
    code = getattr(e, "code", None)
    status = str(getattr(e, "status", "") or "").upper()

    retry_after = None
    m = re.search(r"retry(?:\s+in|delay)\D{0,10}(\d+(?:\.\d+)?)\s*s", low)
    if m:
        retry_after = float(m.group(1))

    if isinstance(e, errors.APIError):
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            # quota theo NGÀY (hoặc model không có quota miễn phí)
            if re.search(r"per[\s_]?day|daily|limit:\s*0\b", low):
                return "daily", retry_after
            if retry_after and retry_after > 180:
                return "daily", retry_after
            return "rate", retry_after
        # máy chủ quá tải (peak demand): 503 UNAVAILABLE / 504 DEADLINE_EXCEEDED -> nghỉ model đó vài phút
        if (code in (503, 504) or status in ("UNAVAILABLE", "DEADLINE_EXCEEDED")
                or re.search(r"high demand|overloaded", low)):
            return "overload", retry_after
        if code in (500, 502) or status == "INTERNAL":
            return "transient", retry_after
        if code in (401, 403) or "api key not valid" in low or "api_key_invalid" in low:
            return "fatal", None
        if code == 404:
            return "nomodel", None
        if code == 400:
            if "api key" in low:
                return "fatal", None
            return "badrequest", None
        return "transient", retry_after
    # lỗi mạng, timeout...
    return "transient", None


def describe_error(e: Exception, n: int = 300) -> str:
    """Mô tả lỗi để in ra màn hình: loại lỗi, mã (nếu có) và nội dung đã rút gọn."""
    code = getattr(e, "code", None)
    head = type(e).__name__ + (f" [{code}]" if code else "")
    body = one_line(str(e), n) or "(không có nội dung lỗi)"
    return f"{head}: {body}"


def extract_text(resp) -> tuple[str, str, str]:
    """Trả về (văn bản, finish_reason, block_reason). Bỏ qua phần 'thought' của model."""
    text = ""
    finish = ""
    try:
        cands = resp.candidates or []
        if cands:
            c = cands[0]
            finish = str(getattr(c, "finish_reason", "") or "")
            parts = getattr(getattr(c, "content", None), "parts", None) or []
            text = "".join(
                (p.text or "")
                for p in parts
                if getattr(p, "text", None) and not getattr(p, "thought", False)
            )
    except Exception:
        pass
    block = ""
    pf = getattr(resp, "prompt_feedback", None)
    if pf is not None and getattr(pf, "block_reason", None):
        block = str(pf.block_reason)
    return text.strip(), finish, block


def unfence(text: str) -> str:
    t = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    m = re.match(r"^```(?:markdown|md)?[ \t]*\n(.*?)\n```[ \t]*$", t, re.S | re.I)
    if m:
        t = m.group(1).strip()
    return t


def clean_output(text: str, *, preserve_page_tags: bool = False) -> str:
    t = unfence(text)
    page_tags: list[str] = []
    if preserve_page_tags:
        def protect(match: re.Match[str]) -> str:
            page_tags.append(match.group(0))
            return f"\x00{len(page_tags) - 1}\x00"

        t = _PAGE_TAG_RE.sub(protect, t)
    t = sanitize_text(t)
    for index, tag in enumerate(page_tags):
        t = t.replace(f"\x00{index}\x00", tag)
    if t == SENTINEL or (SENTINEL in t and len(t) < len(SENTINEL) + 20):
        return SENTINEL
    return t


# ----------------------------------------------------------------------------
# Nhiều key x nhiều model: vòng xoay ping-pong, cooldown, giới hạn thời gian
# ----------------------------------------------------------------------------
def parse_keys(raw: str | None) -> list[str]:
    """Tách danh sách key (cách nhau dấu phẩy, chấm phẩy hoặc xuống dòng), bỏ trùng, giữ thứ tự."""
    out: list[str] = []
    for k in re.split(r"[,;\s]+", raw or ""):
        k = k.strip().strip("\"'")
        if k and k not in out:
            out.append(k)
    return out


def get_keys(cli_keys: str | None) -> list[str]:
    """Thứ tự ưu tiên: --keys > GEMINI_API_KEYS > GEMINI_API_KEY > GOOGLE_API_KEY."""
    for raw in (cli_keys, os.environ.get("GEMINI_API_KEYS"),
                os.environ.get("GEMINI_API_KEY"), os.environ.get("GOOGLE_API_KEY")):
        keys = parse_keys(raw)
        if keys:
            return keys
    log("Chưa có API key.\n"
        "  1) Tạo key miễn phí tại https://aistudio.google.com/apikey\n"
        f"  2) Ghi vào file {BASE / '.env'} một dòng:  GEMINI_API_KEY=khóa_của_bạn\n"
        "     (nhiều key: GEMINI_API_KEYS=key1,key2,key3; hoặc chọn [15] -> [7] trong menu)")
    sys.exit(2)


def get_client(key: str, timeout: float = DEFAULT_TIMEOUT, api_version: str = API_STABLE) -> genai.Client:
    # timeout của google-genai tính bằng MILLI-GIÂY; không đặt thì một kết nối "lặng thinh" có thể treo rất lâu
    return genai.Client(api_key=key, http_options=types.HttpOptions(timeout=int(timeout * 1000),
                                                                    api_version=api_version))


def is_lite(model: str) -> bool:
    return "flash-lite" in model.lower()


def model_rpm(model: str) -> int:
    """Giới hạn request/phút của gói miễn phí (theo bảng quota của AI Studio): Flash-Lite 15, Flash 5."""
    return 15 if is_lite(model) else 5


@dataclass
class Slot:
    """Một cặp (api_key, model) với trạng thái quota riêng."""
    key: str
    key_no: int
    model: str
    label: str
    paid: bool = False            # True = key trả phí (chốt chặn cuối cùng)
    cooldown_until: float = 0.0   # mốc thời gian (monotonic) cặp được dùng lại sau khi hết quota ngày
    rate_until: float = 0.0       # mốc thời gian được dùng lại sau khi bị 429 theo phút
    last_call: float = 0.0        # lần gọi gần nhất (để giữ đúng giới hạn request/phút)
    errs: int = 0                 # số lỗi liên tiếp (reset khi thành công)
    daily_hits: int = 0           # số lần liên tiếp báo hết quota ngày (reset khi thành công)
    hard: bool = False            # khóa cứng đến hết hôm nay
    reason: str = ""              # daily | nomodel | badkey


class NeedSplit(Exception):
    """Cặp hiện tại không nhận được ngần ấy ảnh trong một request: phải tách thành từng trang."""


class Transcriber:
    def __init__(self, keys: list[str], models: list[str], system_prompt: str, single_text: str,
                 topic: str, timeout: float, max_retries: int, delay: float,
                 switch_after: int = DEFAULT_SWITCH_AFTER, cooldown: float = DEFAULT_COOLDOWN,
                 deadline: float | None = None, peak_wait: float = DEFAULT_PEAK_WAIT,
                 peak_retries: int = DEFAULT_PEAK_RETRIES, lite_pages: int = DEFAULT_LITE_PAGES,
                 paid_key: str = "", paid_model: str = DEFAULT_PAID_MODEL,
                 paid_max_pages: int = DEFAULT_PAID_MAX_PAGES, paid_delay: float = DEFAULT_PAID_DELAY,
                 groq=None):
        self.timeout = timeout
        self.clients: dict[tuple[str, str], genai.Client] = {}
        self.restrict_lite = False  # trang sáng: chỉ dùng Flash-Lite cho tới khi cần đổi model
        multi = len(keys) > 1
        # model đứng trước (ưu tiên) được trải đều qua mọi key trước khi tới model sau
        base = [
            Slot(key=k, key_no=i, model=m, label=(f"k{i}/{m}" if multi else m))
            for m in models for i, k in enumerate(keys, 1)
        ]
        # Hai thứ tự ưu tiên trên CÙNG các cặp (trạng thái quota dùng chung): trang sáng đi Flash-Lite trước,
        # trang tối đi model mạnh trước
        def plan(first: tuple[str, ...]) -> list[Slot]:
            order_m = [m for m in models if m in first] + [m for m in models if m not in first]
            return [s for m in order_m for s in base if s.model == m]
        self._plans = {"bright": plan(BULK_MODELS), "dark": plan(STRONG_MODELS)}
        self.profile = "bright"
        self.slots = self._plans["bright"]
        n = len(self.slots)
        self.order = list(range(n)) + list(range(n - 1, -1, -1))  # ping-pong: 0..N-1, N-1..0, rồi lặp lại
        self.pos = 0
        self.cur = self.slots[0]
        # Key trả phí: KHÔNG nằm trong vòng xoay, chỉ dùng khi mọi cặp miễn phí đã khóa cứng vì hết quota ngày
        self.paid: Slot | None = None
        if paid_key:
            self.paid = Slot(key=paid_key, key_no=0, model=paid_model, label=f"trả phí/{paid_model}", paid=True)
        self.paid_max_pages = max(0, paid_max_pages)
        self.paid_delay = max(0.0, paid_delay)
        self.paid_pages = 0
        self.paid_reqs = 0
        self.paid_tokens = 0
        self.lite_pages = max(1, lite_pages)
        self.system_prompt = system_prompt
        self.single_text = single_text
        self.topic = topic
        self.max_retries = max_retries
        self.delay = delay
        self.switch_after = max(1, switch_after)
        self.cooldown = max(0.0, cooldown)
        self.deadline = deadline
        self.peak_wait = max(0.0, peak_wait)
        self.peak_retries = max(1, peak_retries)
        self.model_peak: dict[str, float] = {}  # model -> mốc monotonic được dùng lại sau khi quá tải
        self.no_media_res: set[str] = set()     # model từ chối tham số media_resolution
        self.last_label = self.cur.label
        self.last_source = self.cur.model
        self.last_fatal = ""
        self.groq = groq
        self.last_groq = False
        self.no_system: set[str] = set()   # model không nhận system_instruction (vd. Gemma)
        self._aliased: set[str] = set()    # model đã thử tên thay thế sau 404
        self.last_fail_kind = ""
        self.idle_hook = None  # gọi khi script chuẩn bị nghỉ chờ quota lâu (dùng cho kiểm tra chất lượng offline)

    def set_profile(self, profile: str) -> None:
        """Đổi thứ tự ưu tiên theo loại trang (dark/bright). Trạng thái quota của từng cặp được giữ nguyên."""
        if profile != self.profile and profile in self._plans:
            self.profile = profile
            self.slots = self._plans[profile]
            self.pos = 0
            self.cur = self.slots[0]

    # ---- thời gian -------------------------------------------------------
    def out_of_time(self) -> bool:
        return bool(self.deadline) and time.monotonic() >= self.deadline

    def sleep(self, sec: float) -> None:
        """Ngủ, nhưng nếu giấc ngủ vượt quá --max-runtime thì dừng ngay (RuntimeLimit)."""
        if self.deadline and time.monotonic() + sec >= self.deadline:
            raise RuntimeLimit()
        if sec > 0:
            time.sleep(sec)

    def delay_now(self, delay: float) -> float:
        """Giây nghỉ giữa hai request: key trả phí không bị giới hạn 5-15 RPM nên nghỉ ngắn hơn."""
        return min(delay, self.paid_delay) if self.cur.paid else delay

    def _pace(self, slot: Slot) -> None:
        """Giữ đúng giới hạn request/phút của từng model (Flash 5 RPM, Flash-Lite 15 RPM)."""
        if slot.paid:
            return
        gap = 60.0 / model_rpm(slot.model)
        wait = gap - (time.monotonic() - slot.last_call)
        if wait > 0:
            self.sleep(wait)

    # ---- chọn cặp --------------------------------------------------------
    def cap(self, slot: Slot) -> int:
        """Số trang tối đa gộp trong một request cho cặp này (Flash-Lite: --lite-pages, mặc định 1)."""
        return self.lite_pages if is_lite(slot.model) else 3

    def _ready_at(self, s: Slot) -> float:
        return max(s.cooldown_until, s.rate_until, self.model_peak.get(s.model, 0.0))

    def _lite_alive(self) -> bool:
        return any(is_lite(x.model) and not x.hard for x in self.slots)

    def _eligible(self, s: Slot) -> bool:
        """Trang sáng chỉ được dùng Flash-Lite, trừ khi mọi Flash-Lite của mọi key đã khóa cứng hoặc đã phải đổi model."""
        return (not self.restrict_lite) or is_lite(s.model) or not self._lite_alive()

    def _usable(self, s: Slot, now: float) -> bool:
        return (not s.hard) and self._eligible(s) and self._ready_at(s) <= now

    def _paid_ok(self) -> bool:
        return (self.paid is not None and not self.paid.hard and self.paid_pages < self.paid_max_pages)

    def _set_cur(self, s: Slot) -> None:
        self.cur = s
        for i, idx in enumerate(self.order):
            if self.slots[idx] is s:
                self.pos = i
                break

    def _advance(self, exclude_models: set[str] | None = None) -> bool:
        """Nhảy sang cặp dùng được kế tiếp theo vòng ping-pong (bỏ qua chính cặp hiện tại
        và các cặp thuộc model trong exclude_models)."""
        now = time.monotonic()
        cur = self.cur
        for _ in range(len(self.order)):
            self.pos = (self.pos + 1) % len(self.order)
            s = self.slots[self.order[self.pos]]
            if s is cur or (exclude_models and s.model in exclude_models):
                continue
            if self._usable(s, now):
                self.cur = s
                return True
        # không có cặp nào khác dùng được: đặt lại pos về cặp hiện tại cho nhất quán
        for i, idx in enumerate(self.order):
            if self.slots[idx] is cur:
                self.pos = i
                break
        return False

    def acquire(self) -> Slot:
        """Trả về cặp dùng được ngay; nếu mọi cặp đang nghỉ thì ngủ đến khi có cặp đầu tiên hết nghỉ."""
        while True:
            now = time.monotonic()
            if all(s.hard for s in self.slots):
                p = self.paid
                if any(s.reason == "daily" for s in self.slots) and self._paid_ok():
                    if self.cur is not p:
                        log(f"    💳 mọi key miễn phí đã hết quota → chuyển sang key TRẢ PHÍ ({p.model}), "
                            f"tối đa {self.paid_max_pages} trang mỗi lần chạy")
                        self.cur = p
                    if self._usable(p, now):
                        return p
                    wait = max(self._ready_at(p) - now, 0.5)
                    log(f"    ⏳ key trả phí đang nghỉ/quá tải: chờ {wait / 60:.1f} phút")
                    self.sleep(wait)
                    continue
                if all(s.reason in ("nomodel", "badkey") for s in self.slots):
                    raise FatalError(self.last_fatal or "không còn cặp key/model nào dùng được")
                raise QuotaExhausted()
            if self._usable(self.cur, now):
                return self.cur
            if self._advance():
                return self.cur
            alive = [s for s in self.slots if not s.hard and self._eligible(s)]
            soonest = min(alive, key=self._ready_at)
            wait = max(self._ready_at(soonest) - now, 0.5)
            hard_n = sum(1 for s in self.slots if s.hard)
            log(f"    ⏳ mọi cặp đang nghỉ/quá tải/giới hạn ({hard_n}/{len(self.slots)} đã khóa cứng): "
                f"chờ {wait / 60:.1f} phút đến khi {soonest.label} dùng lại được")
            if wait >= 120 and self.idle_hook is not None:
                try:
                    self.idle_hook()
                except Exception:  # noqa: BLE001  (kiểm tra phụ không được làm hỏng lượt chạy)
                    pass
            self.sleep(wait)
            self.cur = soonest

    # ---- đánh dấu trạng thái ----------------------------------------------
    def _pool(self, slot: Slot) -> list[Slot]:
        return [self.paid] if (slot.paid and self.paid) else self.slots

    def _daily(self, slot: Slot, short: str) -> None:
        slot.errs = 0
        slot.daily_hits += 1
        if slot.daily_hits >= HARD_AFTER:
            slot.hard = True
            slot.reason = "daily"
            log(f"    ⛔ {slot.label}: báo hết quota ngày {slot.daily_hits} lần liên tiếp → khóa cứng đến hết hôm nay"
                f" — {short[:120]}")
        else:
            slot.cooldown_until = time.monotonic() + self.cooldown
            log(f"    ⚠ {slot.label}: hết quota (thường là quota ngày) lần {slot.daily_hits}/{HARD_AFTER}"
                f" → nghỉ {self.cooldown / 60:.0f} phút rồi thử lại — {short[:120]}")

    def _kill_model(self, slot: Slot, short: str) -> None:
        alias = MODEL_ALIASES.get(slot.model)
        if alias and slot.model not in self._aliased:
            self._aliased.add(slot.model)
            old = slot.model
            log(f"    ⚠ model '{old}' báo không tìm thấy → thử tên '{alias}'")
            for s in self._pool(slot):
                if s.model == old:
                    s.model = alias
                    s.label = s.label.replace(old, alias)
            return
        self.last_fatal = short
        log(f"    ⚠ model '{slot.model}' không tồn tại hoặc không dùng được với key này — {short[:140]}")
        for s in self._pool(slot):
            if s.model == slot.model:
                s.hard, s.reason = True, "nomodel"

    def _kill_key(self, slot: Slot, short: str) -> None:
        self.last_fatal = short
        if slot.paid:
            log(f"    ⚠ key TRẢ PHÍ bị từ chối (sai key, chưa bật billing hoặc không có quyền) — {short[:140]}")
        else:
            log(f"    ⚠ key số {slot.key_no} bị từ chối (sai key hoặc không có quyền) — {short[:140]}")
        for s in self._pool(slot):
            if s.key_no == slot.key_no:
                s.hard, s.reason = True, "badkey"

    # ---- gọi API ---------------------------------------------------------
    def batch_text(self, nums: list[int]) -> str:
        tags = ", ".join(f"<<<PAGE_{n:05d}>>>" for n in nums)
        return render_prompt(
            "process_book_batch",
            page_count=len(nums),
            page_numbers=", ".join(str(n) for n in nums),
            tags=tags,
            topic=self.topic,
        )

    def _call(self, slot: Slot, images: list[bytes], user_text: str, temperature: float):
        system = self.system_prompt
        contents = [types.Part.from_bytes(data=img, mime_type="image/jpeg") for img in images]
        cfg = dict(temperature=temperature, safety_settings=SAFETY_OFF)
        if slot.model in self.no_system:  # model không nhận system_instruction (vd. Gemma): gộp vào lời nhắn
            contents.append(system + "\n\n" + user_text)
        else:
            contents.append(user_text)
            cfg["system_instruction"] = system
        if slot.model not in self.no_media_res and hasattr(types, "MediaResolution"):
            cfg["media_resolution"] = types.MediaResolution.MEDIA_RESOLUTION_HIGH  # giữ dấu tiếng Việt, chỉ số nhỏ
        return self._client(slot).models.generate_content(
            model=slot.model, contents=contents, config=types.GenerateContentConfig(**cfg),
        )

    def _client(self, slot: Slot):
        ver = API_BETA if needs_beta(slot.model) else API_STABLE
        if (slot.key, ver) not in self.clients:
            self.clients[(slot.key, ver)] = get_client(slot.key, self.timeout, ver)
        return self.clients[(slot.key, ver)]

    def run_request(self, images: list[bytes], user_text: str,
                    profile: str = "bright") -> tuple[str | None, str, bool]:
        """Gửi một request (1 hoặc nhiều ảnh rời).
        Trả về (văn bản thô hoặc None nếu thất bại, ghi chú, bị cắt do MAX_TOKENS). Khi thất bại, last_fail_kind cho biết
        lý do (recitation | overload | transient | empty | badrequest)..
        Ném NeedSplit nếu cặp hiện tại không nhận ngần ấy ảnh (Flash-Lite), hoặc nhóm nhiều trang dính RECITATION:
        người gọi tách thành từng trang để cô lập trang bị vướng."""
        self.set_profile(profile)
        self.restrict_lite = (profile == "bright")
        self.last_fail_kind = ""
        self.last_groq = False
        empty_tries = 0
        peaks = 0
        recite_events = 0              # số lần Gemini từ chối (RECITATION) cho request này
        inject = False                 # nhánh fallback: ảnh biến đổi nhẹ + chèn [§] vào output
        groq_tried = False
        send = images                  # ảnh gửi đi
        while True:
            slot = self.acquire()
            if len(send) > self.cap(slot):
                raise NeedSplit()
            temperature = TEMPERATURES[min(empty_tries, len(TEMPERATURES) - 1)]
            self._pace(slot)
            try:
                slot.last_call = time.monotonic()
                resp = self._call(slot, send, user_text + (INJECT_TEXT if inject else ""), temperature)
            except Exception as e:  # noqa: BLE001
                kind, retry_after = classify_error(e)
                short = one_line(str(e))
                detail = describe_error(e)
                if kind == "badrequest":
                    low = short.lower()
                    if "resolution" in low and slot.model not in self.no_media_res:
                        self.no_media_res.add(slot.model)
                        log(f"    ⚠ {slot.model}: không nhận tham số media_resolution → bỏ tham số này cho model đó")
                        continue
                    if "instruction" in low and slot.model not in self.no_system:
                        self.no_system.add(slot.model)
                        log(f"    ⚠ {slot.model}: không nhận system_instruction → gộp vào lời nhắn cho model đó")
                        continue
                if kind == "fatal":
                    self._kill_key(slot, short)
                    continue
                if kind == "nomodel":
                    self._kill_model(slot, short)
                    continue
                if kind == "daily":
                    self._daily(slot, short)
                    continue
                if kind == "badrequest":
                    self.last_fail_kind = "badrequest"
                    return None, short, False
                if kind == "overload":
                    # Quá tải là của CẢ model (mọi key): nghỉ model này, chuyển sang model khác còn quota.
                    # Mọi model đều quá tải thì acquire() tự chờ đến khi model nghỉ sớm nhất dùng lại được.
                    peaks += 1
                    if peaks > self.peak_retries:
                        self.last_fail_kind = "overload"
                        return None, (f"máy chủ quá tải liên tục ({self.peak_retries} đợt), bỏ qua: {detail}"), False
                    self.model_peak[slot.model] = time.monotonic() + self.peak_wait
                    log(f"    ⏳ {slot.model}: máy chủ quá tải (đợt {peaks}/{self.peak_retries}) → nghỉ model này "
                        f"{self.peak_wait / 60:.0f} phút | {detail}")
                    if self._advance():
                        log(f"    → chuyển sang {self.cur.label}")
                    continue

                # rate (429 theo phút) hoặc transient
                slot.errs += 1
                label = "giới hạn theo phút (429)" if kind == "rate" else "lỗi tạm thời"
                if slot.errs > self.max_retries:
                    if kind == "rate":
                        log(f"    ⚠ {slot.label}: vẫn bị giới hạn sau {self.max_retries} lần thử, coi như hết quota")
                        self._daily(slot, short)
                        continue
                    slot.errs = 0
                    self.last_fail_kind = "transient"
                    return None, f"lỗi tạm thời, bỏ qua: {detail}", False
                base = 10 if kind == "rate" else 5
                wait = (retry_after + 1.0) if retry_after else min(base * 2 ** (slot.errs - 1), 120)
                wait += random.uniform(0, 2)

                # Lỗi liên tiếp trên một cặp: nhảy sang cặp kế (nếu còn) thay vì chờ đủ số lần thử lại
                if slot.errs >= self.switch_after and len(self.slots) > 1 and not slot.paid:
                    old = slot
                    if kind == "rate":
                        old.rate_until = time.monotonic() + wait
                    if self._advance():
                        log(f"    ⚠ {old.label}: {label} {old.errs} lần liên tiếp | {detail}")
                        log(f"    → chuyển sang {self.cur.label}")
                        self.sleep(1.0)
                        continue
                log(f"    … {label} ({slot.label}): chờ {wait:.0f}s rồi thử lại "
                    f"({slot.errs}/{self.max_retries}) | {detail}")
                self.sleep(wait)
                continue

            text, finish, block = extract_text(resp)
            slot.errs = 0
            if slot.paid:
                um = getattr(resp, "usage_metadata", None)
                self.paid_reqs += 1
                self.paid_tokens += int(getattr(um, "total_token_count", 0) or 0)
            if text:
                text = clean_output(text, preserve_page_tags=len(images) > 1)
                slot.daily_hits = 0  # Google vẫn nhả slot: bỏ đếm khóa cứng
                self.last_label = slot.label
                self.last_source = slot.model + (" (trả phí)" if slot.paid else "")
                if slot.paid:
                    self.paid_pages += len(images)
                truncated = "MAX_TOKENS" in finish.upper()
                return text, ("bị cắt do MAX_TOKENS" if truncated else ""), truncated
            reason = block or finish or "rỗng"
            if "RECITATION" in finish.upper():
                # Luồng RECITATION thống nhất, giống nhau ở mọi model và key
                recite_events += 1
                if len(images) > 1:
                    raise NeedSplit()  # bước 1: tách xuống 1 trang/request để cô lập đúng trang bị vướng
                if recite_events == 1:
                    # bước 2: MỘT lần nhánh fallback kết hợp trên Gemini (ảnh biến đổi nhẹ + chèn [§])
                    send = [perturb_jpeg(b) for b in images]
                    inject = True
                    log(f"    ↺ {slot.label}: RECITATION → thử 1 lần nhánh fallback (ảnh biến đổi nhẹ + chèn [§])")
                    continue
                inject = False
                if self.groq is not None and self.groq.available() and not groq_tried:
                    # bước 3: chuyển ảnh gốc sang Groq Vision (không có bộ lọc RECITATION), prompt chép nguyên văn
                    groq_tried = True
                    log("    ⇢ Gemini vẫn từ chối (RECITATION) → gửi trang này sang Groq Vision")
                    gtext, gmodel, gnote = self.groq.transcribe(images[0], self.system_prompt, user_text)
                    if gtext:
                        gtext = sanitize_text(gtext)
                        self.last_source = "groq/" + gmodel.split("/")[-1]
                        self.last_label = self.last_source
                        self.last_groq = True
                        return gtext, "Groq (RECITATION): nên kiểm tra lại dấu tiếng Việt", False
                    log(f"    ✘ Groq cũng không chép được: {gnote}")
                self.last_fail_kind = "recitation"
                return None, "Gemini từ chối chép (RECITATION)" + (" và Groq không chép được" if groq_tried else ""), False
            empty_tries += 1
            if empty_tries >= len(TEMPERATURES):
                self.last_fail_kind = "empty"
                return None, f"Gemini trả về rỗng ({reason})", False
            log(f"    … phản hồi rỗng ({reason}); thử lại {empty_tries}/{len(TEMPERATURES) - 1}")
            self.sleep(self.delay)

    def paid_note(self) -> str:
        if self.paid is None:
            return ""
        if self.paid_reqs:
            return (f"Key trả phí ({self.paid.model}): {self.paid_pages} trang, {self.paid_reqs} request, "
                    f"{self.paid_tokens:,} token (đối chiếu với bảng giá hiện tại của Google để biết chi phí).")
        return "Key trả phí: chưa phải dùng trong lần chạy này."


# ----------------------------------------------------------------------------
# Gộp nhiều trang trong 1 request: tách theo thẻ <<<PAGE_xxxxx>>>
# ----------------------------------------------------------------------------
_PAGE_TAG = re.compile(r"<<<\s*PAGE_(\d+)\s*>>>")


def parse_batch(raw: str, expected: list[int]) -> dict[int, str] | None:
    """Tách phản hồi nhiều trang. Trả về None nếu thiếu/thừa/trùng thẻ hoặc có trang rỗng
    (khi đó người gọi chạy lại từng trang một)."""
    parts = _PAGE_TAG.split(unfence(raw))
    if len(parts) < 3:
        return None
    nums = [int(x) for x in parts[1::2]]
    bodies = parts[2::2]
    if sorted(nums) != sorted(expected):
        return None
    result: dict[int, str] = {}
    for n, body in zip(nums, bodies):
        t = clean_output(body)
        if not t:
            return None
        result[n] = t
    return result


def _run_group(profile: str, grp: list[int], imgs: dict[int, bytes], tr: Transcriber,
               out: dict[int, tuple[str | None, str, str]]) -> None:
    """Chép một nhóm trang cùng loại (tối/sáng): gộp 1 request nếu từ 2 trang; lỗi định dạng thì chạy lại từng trang."""
    if len(grp) >= 2:
        try:
            raw, note, truncated = tr.run_request([imgs[n] for n in grp], tr.batch_text(grp), profile)
        except NeedSplit:  # cặp hiện tại là Flash-Lite: chạy từng trang, không cần báo lỗi
            pass
        else:
            parsed = parse_batch(raw, grp) if (raw is not None and not truncated) else None
            if parsed is not None:
                for n in grp:
                    out[n] = (parsed[n], "", tr.last_source)
                return
            if raw is None:
                why = note
            elif truncated:
                why = "chạm MAX_TOKENS"
            else:
                why = "thiếu hoặc sai thẻ phân tách trang"
            log(f"    ↺ gộp {len(grp)} trang không dùng được ({why}) → chạy lại từng trang")

    for n in grp:
        raw, note, truncated = tr.run_request([imgs[n]], tr.single_text, profile)
        if raw is None:
            out[n] = (None, note, "fail:" + (tr.last_fail_kind or "transient"))
            continue
        text = clean_output(raw)
        if truncated:
            text += "\n\n[không rõ — trang này có thể bị cắt cụt]"
        out[n] = (text, note, tr.last_source)


def transcribe_pages(doc, nums: list[int], args, tr: Transcriber,
                     out: dict[int, tuple[str | None, str, str]],
                     debug_dir: Path | None = None) -> None:
    """Render các trang rồi chép theo nhóm: trang tối (ưu tiên model mạnh) trước, trang sáng (Flash-Lite 500 RPD) sau.
    Kết quả (văn bản, ghi chú, model đã chép) điền dần vào `out` (nếu bị ngắt giữa chừng thì phần đã xong vẫn được lưu)."""
    imgs: dict[int, bytes] = {}
    darks: dict[int, bool] = {}
    try:
        for n in nums:
            try:
                debug_path = debug_dir / f"p{n:05d}.jpg" if debug_dir is not None else None
                imgs[n], darks[n] = render_page(
                    doc, n - 1, args.dpi, args.contrast, not args.no_autocontrast,
                    args.dark_threshold, args.wm_white, debug_path,
                )
                if debug_path is not None:
                    log(f"  Ảnh debug trang {n}: {debug_path}")
            except Exception as e:  # noqa: BLE001  (vd. lỗi render một trang)
                out[n] = (None, f"lỗi render: {one_line(str(e))}", "fail:render")
        good = [n for n in nums if n in imgs]
        for profile, grp in (("dark", [n for n in good if darks[n]]),
                             ("bright", [n for n in good if not darks[n]])):
            if grp:
                _run_group(profile, grp, imgs, tr, out)
    finally:
        imgs.clear()
        gc.collect()


# ----------------------------------------------------------------------------
# Gộp trang -> sách / chương
# ----------------------------------------------------------------------------
_STRUCT = re.compile(r"^\s*(#{1,6}\s|[-*+]\s|\d+[.)]\s|\||>|\*\*|<)")


def _continues(prev: str, nxt: str) -> bool:
    """Đoạn văn cuối trang trước có nối sang đầu trang sau không (heuristic thận trọng)."""
    prev_lines = prev.rstrip().splitlines()
    nxt_lines = nxt.lstrip().splitlines()
    if not prev_lines or not nxt_lines:
        return False
    last, first = prev_lines[-1], nxt_lines[0]
    if not last.strip() or not first.strip():
        return False
    if _STRUCT.match(last) or _STRUCT.match(first):
        return False
    if re.search(r"[.!?:;…)\]»”\"']\s*$", last):
        return False
    return first.lstrip()[0].islower()


def join_pages(pages: list[str]) -> str:
    blocks = [pages[0]]
    for t in pages[1:]:
        if _continues(blocks[-1], t):
            blocks[-1] = blocks[-1].rstrip() + " " + t.lstrip()
        else:
            blocks.append(t)
    return "\n\n".join(blocks)


def split_chapters(text: str) -> list[tuple[str, str]]:
    chunks: list[tuple[str, str]] = []
    title = "Mở đầu"
    cur: list[str] = []
    in_toc = False
    for line in text.splitlines():
        if line.strip() == "<!-- toc:start -->":
            in_toc = True
        elif line.strip() == "<!-- toc:end -->":
            in_toc = False
        if not in_toc and re.match(r"^#\s+\S", line):
            body = "\n".join(cur).strip()
            if body:
                chunks.append((title, body))
            title = line[2:].strip()
            cur = [line]
        else:
            cur.append(line)
    body = "\n".join(cur).strip()
    if body:
        chunks.append((title, body))
    return chunks


@dataclass(frozen=True)
class TocEntry:
    title: str
    level: int
    page: int | None = None


TOC_THRESHOLD = 0.85
_TOC_LABEL_RE = re.compile(r"\b(?:MỤC\s+LỤC|NỘI\s+DUNG|TABLE\s+OF\s+CONTENTS)\b", re.I)
_TOC_PAGE_RE = re.compile(r"^(.*?)(?:\.{2,}|\s|\t|\|)+([0-9]+|[ivxlcdm]+)\s*\|?\s*$", re.I)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_NUMBERED_HEADING_RE = re.compile(r"^\s*((?:\d+\.)+\d*\.?)\s*(.*?)\s*$")
_AUTHOR_TAIL_RE = re.compile(
    r"\s+((?:(?:PGS(?:\.?\s*TS)?|GS|TS|ThS|BS(?:\.?CKI{1,2})?)\.?\s+)"
    r"[A-ZÀ-ỸĐ][A-Za-zÀ-ỹĐđ.'’-]*(?:\s+[A-ZÀ-ỸĐ][A-Za-zÀ-ỹĐđ.'’-]*){1,4})\.?\s*$",
)


def _roman_number(value: str) -> int | None:
    value = value.upper()
    if not re.fullmatch(r"[IVXLCDM]+", value):
        return None
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total, previous = 0, 0
    for char in reversed(value):
        amount = values[char]
        total += -amount if amount < previous else amount
        previous = max(previous, amount)
    return total


def _toc_page_ids(pages: dict[int, str]) -> set[int]:
    ids: set[int] = set()
    for number in sorted(pages):
        if number > 25:
            continue
        text = pages[number]
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        numbered = sum(bool(_TOC_PAGE_RE.match(line)) for line in lines)
        has_label = any(_TOC_LABEL_RE.fullmatch(line.strip("# :")) for line in lines)
        if has_label or (lines and numbered / len(lines) >= 0.4):
            ids.add(number)
    return ids


def _toc_level(title: str, indent: int = 0) -> int:
    if re.match(r"^\s*Chương\s+\w+", title, re.I):
        return 1
    m = re.match(r"^\s*(\d+(?:\.\d+)*)(?:\.)?\s+", title)
    if m:
        token = m.group(1)
        return min(4, token.count(".") + 2)
    if title.strip().isupper():
        return 1
    return min(4, max(1, indent // 2 + 1))


def _parse_toc_lines(lines: list[str]) -> list[TocEntry]:
    entries: list[TocEntry] = []
    pending = ""
    pending_indent = 0
    for raw in lines:
        line = raw.strip()
        if not line or _TOC_LABEL_RE.fullmatch(line.strip("# :")):
            continue
        # Markdown table borders and separator rows are not TOC entries.
        if re.fullmatch(r"\|?[\s:|-]+\|?", line):
            continue
        m = _TOC_PAGE_RE.match(line)
        if not m:
            if pending:
                pending += " " + line
            else:
                pending = re.sub(r"^\|?|\|?$", "", line).strip()
                pending_indent = len(raw) - len(raw.lstrip())
            continue
        title = m.group(1).strip(" .\t|")
        page_token = m.group(2)
        if pending:
            title = (pending + " " + title).strip()
            indent = pending_indent
            pending = ""
        else:
            indent = len(raw) - len(raw.lstrip())
        title = re.sub(r"\s+", " ", title).strip()
        title = re.sub(r"^\|+\s*|\s*\|+$", "", title).strip()
        title = re.sub(r"\.{2,}\s*$", "", title).strip()
        if len(title) < 2:
            continue
        page = int(page_token) if page_token.isdigit() else _roman_number(page_token)
        entries.append(TocEntry(title, _toc_level(title, indent), page))
    return entries


def parse_toc(pages: dict[int, str]) -> list[TocEntry]:
    """Đọc mục lục từ tối đa 25 trang đầu; nội dung trang được phát hiện sẽ được gom liên tiếp."""
    ids = _toc_page_ids(pages)
    groups: list[list[str]] = []
    previous = 0
    for number in sorted(ids):
        if not groups or number != previous + 1:
            groups.append([])
        groups[-1].extend(pages[number].splitlines())
        previous = number
    return [entry for group in groups for entry in _parse_toc_lines(group)]


def _comparison_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"^\s*Chương\s+\w+[\s.:—-]*", "", text, flags=re.I)
    text = re.sub(r"^\s*\d+(?:\.\d+)*\.?\s*", "", text)
    text = _AUTHOR_TAIL_RE.sub("", text)
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.replace("đ", "d")
    return re.sub(r"[\W_]+", "", text, flags=re.UNICODE)


def _author_suffix(title: str) -> tuple[str, str]:
    match = _AUTHOR_TAIL_RE.search(title)
    if not match:
        if re.fullmatch(
            r"[A-ZÀ-ỸĐ][A-Za-zÀ-ỹĐđ.'’-]*(?:\s+[A-ZÀ-ỸĐ][A-Za-zÀ-ỹĐđ.'’-]*){1,4}",
            title.strip(),
        ) and any(char.islower() for char in title):
            return "", title.strip()
        return title, ""
    author = re.sub(
        r"^(?:PGS(?:\.?\s*TS)?|GS|TS|ThS|BS(?:\.?CKI{1,2})?)\.?\s+",
        "",
        match.group(1).strip(),
        flags=re.I,
    )
    heading_title = title[:match.start()].rstrip()
    if not heading_title:
        return "", author
    return heading_title, author


def _line_pdf_page(line_number: int, pages: dict[int, str] | None) -> int | None:
    if not pages:
        return None
    ordered = sorted(pages)
    target = max(0, line_number)
    traversed = 0
    for number in ordered:
        traversed += max(1, len(pages[number].splitlines()))
        if target < traversed:
            return number
    return ordered[-1] if ordered else None


def normalize_headings(
    body: str,
    toc: list[TocEntry],
    *,
    threshold: float = TOC_THRESHOLD,
    pages: dict[int, str] | None = None,
) -> tuple[str, list[str]]:
    """Gán cấp heading theo TOC; khi thiếu TOC chỉ áp dụng heuristic đánh số/tác giả."""
    import difflib
    lines = body.splitlines()
    headings: list[tuple[int, int, str]] = []
    in_toc = False
    for index, line in enumerate(lines):
        if line.strip() == "<!-- toc:start -->":
            in_toc = True
            continue
        if line.strip() == "<!-- toc:end -->":
            in_toc = False
            continue
        match = _HEADING_RE.match(line)
        if match and not in_toc:
            headings.append((index, len(match.group(1)), match.group(2)))

    assigned: dict[int, tuple[int, TocEntry]] = {}
    used_entries: set[int] = set()
    previous_line = -1
    page_offsets: list[int] = []
    if toc:
        for entry_index, entry in enumerate(toc):
            key = _comparison_text(entry.title)
            candidates = []
            for heading_index, (line_no, _level, title) in enumerate(headings):
                if heading_index in assigned or line_no <= previous_line:
                    continue
                score = difflib.SequenceMatcher(None, key, _comparison_text(title)).ratio()
                if score >= threshold:
                    candidate_page = _line_pdf_page(line_no, pages)
                    page_distance = 0
                    if entry.page is not None and candidate_page is not None:
                        offset = statistics.median(page_offsets) if page_offsets else 0
                        page_distance = abs(candidate_page - (entry.page + offset))
                    candidates.append((score, -page_distance, -line_no, heading_index, candidate_page))
            if not candidates:
                continue
            _score, _distance, _order, heading_index, candidate_page = max(candidates)
            assigned[heading_index] = (entry_index, entry)
            used_entries.add(entry_index)
            previous_line = headings[heading_index][0]
            if entry.page is not None and candidate_page is not None:
                page_offsets.append(candidate_page - entry.page)

    output = list(lines)
    downgraded: list[str] = []
    inserted_authors: dict[int, str] = {}
    for heading_index, (line_no, old_level, title) in enumerate(headings):
        level = old_level
        author_title, author = _author_suffix(title)
        if heading_index in assigned:
            _entry_index, entry = assigned[heading_index]
            level = entry.level
        elif toc and old_level == 1:
            level = 2
            downgraded.append(title)
        else:
            numbered = _NUMBERED_HEADING_RE.match(title)
            if numbered:
                token = numbered.group(1).rstrip(".")
                if "." in token:
                    level = min(6, token.count(".") + 2)
                else:
                    level = max(level, 2)
        if author:
            if author_title:
                output[line_no] = f"{'#' * level} {author_title}"
                inserted_authors[line_no] = author
            else:
                output[line_no] = author
        else:
            output[line_no] = f"{'#' * level} {title}"
    if inserted_authors:
        expanded: list[str] = []
        for index, line in enumerate(output):
            expanded.append(line)
            if index in inserted_authors:
                expanded.append(inserted_authors[index])
        output = expanded

    missing: list[str] = []
    if toc:
        in_toc = False
        for entry_index, entry in enumerate(toc):
            if entry_index in used_entries:
                continue
            key = _comparison_text(entry.title)
            best: tuple[float, int] | None = None
            for index, line in enumerate(output):
                if line.strip() == "<!-- toc:start -->":
                    in_toc = True
                    continue
                if line.strip() == "<!-- toc:end -->":
                    in_toc = False
                    continue
                if in_toc or _HEADING_RE.match(line):
                    continue
                score = difflib.SequenceMatcher(None, key, _comparison_text(line.strip())).ratio()
                if best is None or score > best[0]:
                    best = (score, index)
            if best and best[0] >= 0.9:
                output[best[1]] = f"{'#' * entry.level} {output[best[1]].strip()}"
                used_entries.add(entry_index)
            else:
                missing.append(f"{entry.title}" + (f" (trang {entry.page})" if entry.page is not None else ""))

    result = "\n".join(output)
    nonblank: list[tuple[int, int, str]] = []
    in_toc = False
    for index, line in enumerate(result.splitlines()):
        if line.strip() == "<!-- toc:start -->":
            in_toc = True
            continue
        if line.strip() == "<!-- toc:end -->":
            in_toc = False
            continue
        if in_toc:
            continue
        match = _HEADING_RE.match(line)
        if match:
            nonblank.append((index, len(match.group(1)), match.group(2)))
    adjacent = [
        f"{first[2]} ↔ {second[2]}"
        for first, second in zip(nonblank, nonblank[1:])
        if second[0] - first[0] < 5
    ]
    jumps = [
        f"h{first[1]} → h{second[1]}: {first[2]} → {second[2]}"
        for first, second in zip(nonblank, nonblank[1:])
        if second[1] > first[1] + 1
    ]
    counts = {f"h{level}": sum(1 for _line, found_level, _title in nonblank if found_level == level)
              for level in (1, 2, 3)}
    report = [
        f"Mục lục: {len(toc)} mục; khớp {len(used_entries)}; chưa khớp {len(missing)}.",
        "Chưa khớp: " + ("; ".join(missing) if missing else "không có."),
        "H1 hạ cấp do không khớp: " + ("; ".join(downgraded) if downgraded else "không có."),
        "H1 liền kề dưới 5 dòng: " + ("; ".join(adjacent) if adjacent else "không có."),
        "Nhảy cấp: " + ("; ".join(jumps) if jumps else "không có."),
        f"Tổng heading: h1={counts['h1']}, h2={counts['h2']}, h3={counts['h3']}.",
    ]
    return result, report


def merge_book(name: str, work: Path, total: int, out_dir: Path,
               split: bool, join: bool, *, no_heading_fix: bool = False,
               no_toc: bool = False, toc_threshold: float = TOC_THRESHOLD,
               dry_run: bool = False, track_changes: bool = False) -> dict:
    pages: list[str] = []
    page_map: dict[int, str] = {}
    missing: list[int] = []
    review: list[int] = []
    for n in range(1, total + 1):
        pf = work / f"p{n:05d}.md"
        if not pf.exists():
            missing.append(n)
            continue
        t = sanitize_text(pf.read_text(encoding="utf-8")).strip()
        if not t or t == SENTINEL:
            continue
        if "[không rõ" in t:
            review.append(n)
        pages.append(t)
        page_map[n] = t

    outputs: list[Path] = []
    heading_report: list[str] = []
    changed_outputs = 0
    if pages:
        toc_ids = _toc_page_ids(page_map) if not no_toc and not no_heading_fix else set()
        toc_path = work / "toc.txt"
        used_manual_toc = False
        toc: list[TocEntry] = []
        if toc_ids:
            toc = parse_toc(page_map)
        if toc_path.exists() and not no_toc and not no_heading_fix:
            used_manual_toc = True
            toc = []
            for line_number, raw in enumerate(toc_path.read_text(encoding="utf-8").splitlines(), 1):
                if not raw.strip() or raw.lstrip().startswith("#"):
                    continue
                fields = raw.split("\t")
                if len(fields) != 3 or fields[0] not in {"1", "2", "3", "4"}:
                    raise ValueError(f"{toc_path}:{line_number}: định dạng cần level<TAB>tiêu đề<TAB>trang")
                page = int(fields[2]) if fields[2].strip().isdigit() else _roman_number(fields[2].strip())
                toc.append(TocEntry(fields[1].strip(), int(fields[0]), page))
        if toc_ids and not used_manual_toc and not dry_run:
            atomic_write(
                work / "toc.auto.txt",
                "".join(f"{entry.level}\t{entry.title}\t{entry.page or ''}\n" for entry in toc),
            )
        body_pages: list[str] = []
        in_toc = False
        for number in sorted(page_map):
            marked = number in toc_ids
            if marked and not in_toc:
                body_pages.append("<!-- toc:start -->")
            elif not marked and in_toc:
                body_pages.append("<!-- toc:end -->")
            body_pages.append(page_map[number])
            in_toc = marked
        if in_toc:
            body_pages.append("<!-- toc:end -->")
        body = join_pages(body_pages) if join else "\n\n".join(body_pages)
        if not no_heading_fix:
            body, heading_report = normalize_headings(
                body, toc if not no_toc else [], threshold=toc_threshold, pages=page_map
            )
        if not no_heading_fix:
            heading_report.insert(1, f"Mục lục ghi đè: {'có' if used_manual_toc else 'không'}.")
        for line in heading_report:
            log("  " + line)
        report_h1 = 0
        inside_toc = False
        for line in body.splitlines():
            if line.strip() == "<!-- toc:start -->":
                inside_toc = True
            elif line.strip() == "<!-- toc:end -->":
                inside_toc = False
            elif not inside_toc and re.match(r"^#\s", line):
                report_h1 += 1
        if toc and not no_heading_fix and report_h1 != sum(1 for entry in toc if entry.level == 1):
            log("  ⚠ CẢNH BÁO: số H1 sau chuẩn hóa khác số chương cấp 1 trong mục lục.")
        base = safe_filename(name)
        if split:
            chunks = split_chapters(body)
            folder = out_dir / base
            expected: dict[Path, str] = {}
            for i, (title, chunk) in enumerate(chunks, 1):
                path = folder / f"{i:02d} - {safe_filename(title)}.md"
                expected[path] = chunk + "\n"
            existing = set(folder.glob("*.md")) if folder.is_dir() else set()
            if track_changes:
                changed_outputs = sum(
                    1 for path, content in expected.items()
                    if not path.exists() or path.read_text(encoding="utf-8") != content
                ) + len(existing - set(expected))
            if not dry_run:
                folder.mkdir(parents=True, exist_ok=True)
                for old in existing - set(expected):
                    old.unlink()
                for path, content in expected.items():
                    atomic_write(path, content)
                    outputs.append(path)
        else:
            path = out_dir / f"{base}.md"
            content = body + "\n"
            if track_changes:
                changed_outputs = int(not path.exists() or path.read_text(encoding="utf-8") != content)
            if not dry_run:
                atomic_write(path, content)
                outputs.append(path)
    return {"outputs": outputs, "missing": missing, "review": review, "heading_report": heading_report,
            "body": body if pages else "", "changed_outputs": changed_outputs}


# ----------------------------------------------------------------------------
# Xử lý một cuốn sách
# ----------------------------------------------------------------------------
def run_quality(work: Path, total: int, sources: dict, src_path: Path, args, brief: bool = False) -> None:
    """Kiểm tra chất lượng tăng dần, lưu cache/báo cáo và cập nhật sources.json."""
    pages: dict[int, str] = {}
    for n in range(1, total + 1):
        f = work / f"p{n:05d}.md"
        if f.exists():
            try:
                pages[n] = f.read_text(encoding="utf-8")
            except OSError as e:
                log(f"  (không đọc được trang {n} để kiểm tra chất lượng: {one_line(str(e))})")
    cache_path = work / "quality.json"
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    except (OSError, UnicodeError, json.JSONDecodeError) as e:
        log(f"  (không đọc được cache chất lượng; sẽ kiểm tra lại: {one_line(str(e))})")
        cache = {}
    rechecked = getattr(args, "_quality_rechecked", set())
    work_key = str(work.resolve())
    force_recheck = bool(getattr(args, "recheck_quality", False)) and work_key not in rechecked

    def report_progress(done: int, count: int) -> None:
        log(f"  Tiến độ kiểm tra chất lượng: {done}/{count} trang mới")

    try:
        vocab_path = getattr(args, "vocab", None)
        vocab = quality_check.load_vocab(vocab_path) if vocab_path else getattr(args, "vocab_set", set())
        res, cache = quality_check.analyze_incremental(
            pages,
            cache=cache,
            vocab=vocab,
            max_unclear=args.max_unclear,
            spell=not args.no_spell,
            vocab_path=vocab_path,
            force_recheck=force_recheck,
            progress_callback=report_progress,
        )
    except Exception as e:  # noqa: BLE001
        log(f"  (bỏ qua kiểm tra chất lượng: {one_line(str(e))})")
        return
    if force_recheck:
        rechecked.add(work_key)
        args._quality_rechecked = rechecked

    log(f"  Kiểm tra chất lượng: mới {res['new_checked']} trang, bỏ qua "
        f"{res['cached']} trang đã kiểm tra trước đó")
    for line in quality_check.format_report(res, brief=brief):
        log(line)
    sources["_warnings"] = {
        k: res[k] for k in ("checked", "short", "repeat", "unclear", "section", "spell")
    }
    try:
        atomic_write(cache_path, json.dumps(cache, ensure_ascii=False, indent=2))
    except OSError as e:
        log(f"  (không lưu được cache chất lượng: {one_line(str(e))})")

    report_path = work / "quality_report.md"
    reviewed: dict[str, str] = {}
    try:
        old_report = report_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        old_report = ""
    except (OSError, UnicodeError) as e:
        log(f"  (không đọc được báo cáo chất lượng cũ: {one_line(str(e))})")
        old_report = ""
    for line in old_report.splitlines():
        match = re.match(r"- \[([ xX])\] Trang (\d+) .*?<!-- hash:([0-9a-f]{40}) -->\s*$", line)
        if match and match.group(1).lower() == "x":
            reviewed[match.group(2)] = match.group(3)

    issue_sets = {
        "short": set(res["short"]),
        "repeat": set(res["repeat"]),
        "unclear": set(res["unclear"]),
    }
    report_lines = [
        "# Báo cáo kiểm tra chất lượng",
        "",
        "Đánh dấu `[x]` sau khi đã rà soát trang tương ứng.",
        "",
    ]
    for page_num in sorted(cache.get("pages", {}), key=int):
        record = cache["pages"][page_num]
        n = int(page_num)
        parts = []
        if n in issue_sets["short"]:
            parts.append("trang ngắn")
        if record.get("spell"):
            terms = ", ".join(f'"{term}"' for term in record["spell"])
            parts.append(f"chính tả: {terms}")
        if n in issue_sets["repeat"]:
            parts.append("lặp dòng")
        if n in issue_sets["unclear"]:
            parts.append("nhiều [không rõ]")
        if record.get("section"):
            parts.append(f"còn {record['section']} ký tự §")
        if not parts:
            continue
        is_reviewed = reviewed.get(page_num) == record["hash"]
        checkbox = "x" if is_reviewed else " "
        report_lines.append(
            f"- [{checkbox}] Trang {n} — {' | '.join(parts)} "
            f"<!-- hash:{record['hash']} -->"
        )
    if len(report_lines) == 4:
        report_lines.append("Không có trang cần rà soát.")
    try:
        atomic_write(report_path, "\n".join(report_lines) + "\n")
        log(f"  Báo cáo rà soát chất lượng: {report_path}")
    except OSError as e:
        log(f"  (không lưu được báo cáo chất lượng: {one_line(str(e))})")
    try:
        atomic_write(src_path, json.dumps(sources, ensure_ascii=False))
    except OSError as e:
        log(f"  (không lưu được cảnh báo chất lượng vào sources.json: {one_line(str(e))})")


def process_book(pdf: Path, args, out_dir: Path, transcriber: Transcriber | None) -> dict:
    name = book_name(pdf)
    log(f"\n=== {name} ===")
    res = {"name": name, "failed": [], "quota_stop": False, "runtime_stop": False, "skipped": False,
           "missing": [], "review": [], "outputs": [], "recitation_stuck": [], "recitation_groq": []}
    work = out_dir / ".pages" / safe_filename(name)

    try:
        doc_ctx = open_pdf(pdf)
        doc = doc_ctx.__enter__()
    except PDFError as e:
        log(f"  ✘ Không mở được PDF: {log_pdf_error(pdf, e)}")
        res["skipped"] = True
        return res
    except Exception as e:  # noqa: BLE001
        log(f"  ✘ Không mở được PDF: {log_pdf_error(pdf, e)}")
        res["skipped"] = True
        return res

    if doc is not None:
        if doc.needs_pass:
            log("  ✘ PDF có mật khẩu, bỏ qua.")
            res["skipped"] = True
            doc.close()
            return res
        total = doc.page_count
        meta = {"pdf_size": pdf.stat().st_size, "pages": total}
        meta_path = work / "meta.json"

        if not args.test:
            if args.force and work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True, exist_ok=True)
            if meta_path.exists():
                try:
                    old = json.loads(meta_path.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    old = {}
                if old and (old.get("pdf_size") != meta["pdf_size"] or old.get("pages") != total):
                    log("  ⚠ PDF này khác với lần chạy trước (kích thước hoặc số trang). "
                        "Dùng --force để làm lại từ đầu.")
                    res["skipped"] = True
                    doc.close()
                    return res
            else:
                atomic_write(meta_path, json.dumps(meta))

        src_path = work / "sources.json"
        sources: dict[str, str] = {}
        if not args.test and src_path.exists():
            try:
                sources = json.loads(src_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                sources = {}
        redo = getattr(args, "redo_set", set())
        res["recitation_groq"] = sorted(int(x) for x in sources.get("_recitation_groq_fallback", []) if str(x).isdigit())

        if not args.merge_only:
            spec = args.pages or ("1-3" if args.test else "")
            pages = parse_pages(spec, total)
            if args.test:
                todo = pages
                already = 0
            else:
                todo = [n for n in pages
                        if not (work / f"p{n:05d}.md").exists()
                        or base_model(str(sources.get(str(n), ""))) in redo
                        or ("groq" in redo and str(sources.get(str(n), "")).startswith("groq/"))]
                already = len(pages) - len(todo)
            ppr = args.pages_per_req
            log(f"  {total} trang | chọn {len(pages)} | đã xong {already} | cần làm {len(todo)}"
                f" | {ppr} trang/request (Flash-Lite: {transcriber.lite_pages})")

            if not args.test and not args.no_quality:
                last_cnt = {"n": -1}

                def _idle() -> None:  # script sắp nghỉ chờ quota lâu: tranh thủ kiểm tra các trang đã xong
                    cnt = sum(1 for _ in work.glob("p*.md"))
                    if cnt == last_cnt["n"]:
                        return
                    last_cnt["n"] = cnt
                    log("  ⏸ Đang chờ quota: kiểm tra nhanh các trang đã xong (offline, không dùng AI)")
                    run_quality(work, total, sources, src_path, args, brief=True)

                transcriber.idle_hook = _idle

            st = {"done": 0, "prev": 0.0}
            failed_now: dict[int, str] = {}   # trang -> lý do thất bại ở lần thử gần nhất
            groq_pages: set[int] = set(res["recitation_groq"])

            def attempt(pages_list: list[int]) -> str:
                """Làm lần lượt các trang trong danh sách. Trả về "" | "quota" | "runtime"."""
                i = 0
                while i < len(pages_list):
                    size = max(1, ppr)  # model chỉ nhận 1 trang (Flash-Lite) sẽ tự tách nhóm, không tốn request
                    batch = pages_list[i:i + size]
                    i += size
                    out: dict[int, tuple[str | None, str, str]] = {}
                    stop = ""
                    t0 = time.monotonic()
                    try:
                        if transcriber.out_of_time():
                            raise RuntimeLimit()
                        if st["prev"]:
                            wait = transcriber.delay_now(args.delay) - (time.monotonic() - st["prev"])
                            if wait > 0:
                                transcriber.sleep(wait)
                        st["prev"] = time.monotonic()
                        t0 = st["prev"]
                        transcribe_pages(doc, batch, args, transcriber, out,
                                         out_dir / ".debug" if args.test else None)
                    except QuotaExhausted:
                        stop = "quota"
                    except RuntimeLimit:
                        stop = "runtime"
                    except FatalError:
                        raise
                    except Exception as e:  # noqa: BLE001
                        for n in batch:
                            out.setdefault(n, (None, f"lỗi bất ngờ: {one_line(str(e))}", "fail:transient"))

                    dt = (time.monotonic() - t0) / max(len(out), 1)
                    for n in batch:
                        if n not in out:
                            continue
                        text, note, source = out[n]
                        st["done"] += 1
                        if text is None:
                            kind = source[5:] if source.startswith("fail:") else ""
                            failed_now[n] = kind
                            log(f"  ✘ trang {n:>4}/{total} thất bại ({kind or 'không rõ'}): {note}")
                            continue
                        text = strip_watermark_lines(
                            text, getattr(args, "watermark_patterns", DEFAULT_WATERMARK_PATTERNS)
                        )
                        text = sanitize_text(text)
                        failed_now.pop(n, None)
                        if args.test:
                            log(f"\n----- TRANG {n} ({transcriber.last_label}, {dt:.0f}s/trang) -----\n{text}\n")
                            continue
                        atomic_write(work / f"p{n:05d}.md", text)
                        sources[str(n)] = source
                        if source.startswith("groq/"):
                            groq_pages.add(n)
                        else:
                            groq_pages.discard(n)
                        tag = " (trang trống)" if text == SENTINEL else ""
                        extra = f" ⚠ {note}" if note else ""
                        if source.startswith("groq/"):
                            extra += " ⚠ CHÉP BẰNG GROQ (RECITATION): kiểm tra lại dấu tiếng Việt"
                        log(f"  ✔ trang {n:>4}/{total} [{st['done']}] {len(text)} ký tự, {dt:.0f}s/trang{tag}{extra}")

                    if not args.test and any(n in out and out[n][0] is not None for n in batch):
                        if groq_pages or "_recitation_groq_fallback" in sources:
                            sources["_recitation_groq_fallback"] = sorted(groq_pages)
                        atomic_write(src_path, json.dumps(sources, ensure_ascii=False))
                    if stop:
                        return stop
                return ""

            stop = attempt(todo)
            # Trang chưa xong vì lỗi tạm thời / quá tải / phản hồi rỗng: kiên trì làm lại nhiều vòng cho tới khi xong,
            # chạm --max-runtime, hoặc hết quota. Trang bị RECITATION hoặc lỗi cố định không thử lại ở đây.
            max_rounds = args.retry_rounds if args.retry_rounds >= 0 else (10 ** 6 if transcriber.deadline else 5)
            rounds = 0
            while not stop and not args.test:
                pend = sorted(n for n, k in failed_now.items() if k in RETRYABLE)
                if not pend or rounds >= max_rounds:
                    break
                rounds += 1
                wait = min(args.retry_wait * rounds, 600.0)
                log(f"  ↻ Vòng thử lại {rounds}: còn {len(pend)} trang chưa xong ({fmt_ranges(pend)}), "
                    f"chờ {wait:.0f}s rồi làm lại")
                try:
                    transcriber.sleep(wait)
                except RuntimeLimit:
                    stop = "runtime"
                    break
                stop = attempt(pend)
            if stop == "quota":
                res["quota_stop"] = True
            elif stop == "runtime":
                res["runtime_stop"] = True
            res["failed"] = sorted(failed_now)
            res["recitation_stuck"] = sorted(n for n, k in failed_now.items() if k == "recitation")
            res["recitation_groq"] = sorted(groq_pages)

        if transcriber is not None:
            transcriber.idle_hook = None
        if args.test:
            doc.close()
            return res

        merged = merge_book(
            name, work, total, out_dir, args.split, not args.no_join,
            no_heading_fix=args.no_heading_fix,
            no_toc=args.no_toc,
            toc_threshold=args.toc_threshold,
        )
        res["outputs"] = merged["outputs"]
        res["missing"] = merged["missing"]
        res["review"] = merged["review"]
        sources["_heading_report"] = merged["heading_report"]
        try:
            atomic_write(src_path, json.dumps(sources, ensure_ascii=False))
        except OSError as e:
            log(f"  (không lưu được báo cáo heading vào sources.json: {one_line(str(e))})")
        if sources:
            counts: dict[str, int] = {}
            for n in range(1, total + 1):
                if (work / f"p{n:05d}.md").exists():
                    m = sources.get(str(n)) or "không rõ"
                    counts[m] = counts.get(m, 0) + 1
            if counts:
                log("  Model đã chép các trang: " + ", ".join(f"{m} {c}" for m, c in sorted(counts.items(), key=lambda x: -x[1])))

    if res["outputs"]:
        shown = res["outputs"][:3]
        for p in shown:
            log(f"  → {p}")
        if len(res["outputs"]) > len(shown):
            log(f"  → ... và {len(res['outputs']) - len(shown)} file khác trong {res['outputs'][0].parent}")
    if res["missing"]:
        log(f"  ⚠ CHƯA ĐỦ: còn thiếu {len(res['missing'])} trang ({fmt_ranges(res['missing'])}). "
            "File gộp hiện tại chưa hoàn chỉnh, chạy lại để làm tiếp.")
    if res["failed"]:
        log(f"  ✘ Trang lỗi trong lần chạy này: {fmt_ranges(res['failed'])} (sẽ tự thử lại lần sau)")
    if res["review"]:
        log(f"  ? Nên soát với sách giấy (có [không rõ]): {fmt_ranges(res['review'])}")
    if res["recitation_groq"]:
        log(f"  ⚠ RECITATION → Groq: {len(res['recitation_groq'])} trang do Groq Vision chép (Gemini từ chối), "
            f"nên lướt kiểm tra lại dấu tiếng Việt: {fmt_ranges(res['recitation_groq'])}")
    if res["recitation_stuck"]:
        log(f"  ⛔ RECITATION: {len(res['recitation_stuck'])} trang chưa chép được: {fmt_ranges(res['recitation_stuck'])}. "
            "Đặt GROQ_API_KEYS để dùng Groq.")
    if not args.test and not args.no_quality and not res["skipped"]:
        run_quality(work, total, sources, src_path, args)
    doc.close()
    return res


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------
def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def fix_existing(out_dir: Path, args) -> int:
    """Sửa Markdown đã có, không mở PDF và không khởi tạo provider/API."""
    pages_root = out_dir / ".pages"
    dry_run = bool(args.dry_run)
    changed_files = 0
    removed_sections = 0
    residuals: list[str] = []
    books: list[tuple[str, Path, int]] = []

    if pages_root.is_dir():
        for work in sorted((path for path in pages_root.iterdir() if path.is_dir()), key=natural_key):
            if args.book and nfc(args.book).lower() not in nfc(work.name).lower():
                continue
            page_files = sorted(work.glob("p*.md"), key=natural_key)
            if not page_files:
                continue
            meta_path = work / "meta.json"
            total = 0
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    total = int(meta.get("pages", 0))
                except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
                    total = 0
            if total <= 0:
                numbers = [int(match.group(1)) for path in page_files
                           if (match := re.fullmatch(r"p(\d+)\.md", path.name))]
                total = max(numbers, default=0)
                log(f"  ⚠ {work.name}: không có total hợp lệ trong meta.json; dùng trang lớn nhất ({total}).")
            for path in page_files:
                try:
                    original = path.read_text(encoding="utf-8")
                except (OSError, UnicodeError) as e:
                    log(f"  ⚠ Không đọc được {path}: {one_line(str(e))}")
                    continue
                cleaned = sanitize_text(original)
                if original != cleaned:
                    changed_files += 1
                    removed_sections += max(0, original.count("§") - cleaned.count("§"))
                    if not dry_run:
                        backup_dir = work / "_backup_before_fix"
                        backup = backup_dir / path.name
                        if not args.no_backup and not backup.exists():
                            backup_dir.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(path, backup)
                        atomic_write(path, cleaned)
                for line_no, line in enumerate(cleaned.splitlines(), 1):
                    if "§" in line:
                        residuals.append(f"{path}:{line_no}: {line.strip()}")
            books.append((work.name, work, total))

    for name, work, total in books:
        log(f"\n=== Sửa sách cũ: {name} ===")
        merged = merge_book(
            name, work, total, out_dir, args.split, not args.no_join,
            no_heading_fix=args.no_heading_fix,
            no_toc=args.no_toc,
            toc_threshold=args.toc_threshold,
            dry_run=dry_run,
            track_changes=True,
        )
        log(f"  Gộp lại: {len(merged['outputs']) if not dry_run else merged['changed_outputs']} file "
            f"{'dự kiến thay đổi' if dry_run else 'đã thay đổi'}; "
            f"thiếu {len(merged['missing'])} trang.")
        changed_files += merged["changed_outputs"]
        if not dry_run:
            sources_path = work / "sources.json"
            try:
                sources = json.loads(sources_path.read_text(encoding="utf-8")) if sources_path.exists() else {}
            except (OSError, UnicodeError, json.JSONDecodeError):
                sources = {}
            sources["_heading_report"] = merged["heading_report"]
            atomic_write(sources_path, json.dumps(sources, ensure_ascii=False))
            if not args.no_quality:
                run_quality(work, total, sources, sources_path, args)

    for path in sorted(out_dir.glob("*.md"), key=natural_key):
        matching_work = pages_root / safe_filename(path.stem)
        has_page_sources = matching_work.is_dir() and any(matching_work.glob("p*.md"))
        if has_page_sources or (args.book and nfc(args.book).lower() not in nfc(path.name).lower()):
            continue
        try:
            original = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as e:
            log(f"  ⚠ Không đọc được {path}: {one_line(str(e))}")
            continue
        cleaned = sanitize_text(original)
        if not args.no_heading_fix:
            cleaned, report = normalize_headings(
                cleaned, [], threshold=args.toc_threshold
            )
            for report_line in report:
                log(f"  {path.name}: {report_line}")
        if original != cleaned:
            changed_files += 1
            removed_sections += max(0, original.count("§") - cleaned.count("§"))
            if not dry_run:
                backup = path.with_suffix(path.suffix + ".bak")
                if not args.no_backup and not backup.exists():
                    shutil.copy2(path, backup)
                atomic_write(path, cleaned)
        for line_no, line in enumerate(cleaned.splitlines(), 1):
            if "§" in line:
                residuals.append(f"{path}:{line_no}: {line.strip()}")

    log(f"\nBáo cáo sửa dữ liệu cũ: {'DRY-RUN — không ghi file; ' if dry_run else ''}"
        f"{changed_files} trang/file thay đổi; {removed_sections} ký tự § đã xóa.")
    if residuals:
        log(f"  Còn {len(residuals)} dòng có §:")
        for item in residuals[:30]:
            log("    " + item)
        if len(residuals) > 30:
            log(f"    … còn {len(residuals) - 30} dòng khác.")
    else:
        log("  Không còn dòng nào chứa §.")
    return 0


def parse_args() -> argparse.Namespace:
    env_delay = env_float("REQUEST_DELAY", DEFAULT_DELAY)
    env_timeout = env_float("REQUEST_TIMEOUT", DEFAULT_TIMEOUT)
    ap = argparse.ArgumentParser(description="PDF scan -> Markdown bằng Gemini (checkpoint theo trang).")
    ap.add_argument(
        "input",
        nargs="*",
        help="một hoặc nhiều thư mục chứa PDF hoặc file PDF (mặc định: input_pdfs/)",
    )
    ap.add_argument("--out", help="thư mục kết quả (mặc định: output_md/)")
    ap.add_argument("--book", help="chỉ xử lý sách có tên file chứa chuỗi này")
    ap.add_argument("--pages", help="chỉ xử lý các trang này, ví dụ 1-20,25")
    ap.add_argument("--keys", help="nhiều API key cách nhau dấu phẩy (mặc định: GEMINI_API_KEYS / GEMINI_API_KEY)")
    ap.add_argument("--model", default=os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL,
                    help="tên model, có thể nhiều model cách nhau dấu phẩy (dự phòng khi hết quota hoặc lỗi liên tiếp)")
    ap.add_argument("--pages-per-req", type=int, default=DEFAULT_PAGES_PER_REQ, choices=[1, 2, 3],
                    help=f"số trang gộp trong mỗi request, gửi dạng ảnh rời (mặc định {DEFAULT_PAGES_PER_REQ})")
    ap.add_argument("--lite-pages", type=int, default=DEFAULT_LITE_PAGES, choices=[1, 2, 3],
                    help=f"số trang tối đa mỗi request khi chạy Flash-Lite (mặc định {DEFAULT_LITE_PAGES})")
    ap.add_argument("--allow-paid", action="store_true",
                    help="cho phép dùng GEMINI_PAID_API_KEY khi mọi key miễn phí đã hết quota ngày (mặc định TẮT)")
    ap.add_argument("--paid-model", default=os.environ.get("GEMINI_PAID_MODEL") or DEFAULT_PAID_MODEL,
                    help=f"model dùng với key trả phí (mặc định {DEFAULT_PAID_MODEL})")
    ap.add_argument("--paid-max-pages", type=int, default=DEFAULT_PAID_MAX_PAGES,
                    help=f"trần số trang dùng key trả phí trong MỘT lần chạy (mặc định {DEFAULT_PAID_MAX_PAGES})")
    ap.add_argument("--paid-delay", type=float, default=DEFAULT_PAID_DELAY,
                    help=f"giây nghỉ giữa hai request khi dùng key trả phí (mặc định {DEFAULT_PAID_DELAY:g})")
    ap.add_argument("--dark-threshold", type=float, default=DARK_MEAN,
                    help=f"độ sáng trung bình (0-255) dưới mức này thì tăng tương phản mạnh hơn (mặc định {DARK_MEAN}, 0 = tắt)")
    ap.add_argument("--wm-white", type=int, choices=range(256), default=DEFAULT_WM_WHITE,
                    help=f"đẩy điểm trắng để xóa watermark trên trang sáng (mặc định {DEFAULT_WM_WHITE}, 0 = tắt)")
    ap.add_argument("--no-quality", action="store_true",
                    help="tắt bước kiểm tra chất lượng offline sau khi gộp file")
    ap.add_argument("--recheck-quality", action="store_true",
                    help="bỏ qua cache và kiểm tra lại toàn bộ trang")
    ap.add_argument("--no-spell", action="store_true", help="chỉ kiểm tra cấu trúc, bỏ kiểm tra chính tả")
    ap.add_argument("--max-unclear", type=int, default=3,
                    help="trang có từ ngần này thẻ [không rõ] trở lên thì cảnh báo (mặc định 3)")
    ap.add_argument("--vocab", default=str(common.CONFIG_DIR / common.MEDICAL_TERMS_FILE.name),
                    help="file từ vựng y khoa (mỗi dòng một từ) để không báo nhầm chính tả (mặc định medical_terms.txt)")
    ap.add_argument("--no-groq", action="store_true", help="không dùng Groq làm dự phòng RECITATION dù đã có GROQ_API_KEYS")
    ap.add_argument("--retry-rounds", type=int, default=-1,
                    help="số vòng thử lại các trang chưa xong vì lỗi tạm thời (mặc định: không giới hạn nếu có "
                         "--max-runtime, ngược lại 5)")
    ap.add_argument("--retry-wait", type=float, default=DEFAULT_RETRY_WAIT,
                    help=f"giây chờ giữa các vòng thử lại, nhân với số vòng, tối đa 600 (mặc định {DEFAULT_RETRY_WAIT:g})")
    ap.add_argument("--redo-models", default="",
                    help="làm lại các trang do những model này chép (cách nhau dấu phẩy), ví dụ gemini-3.1-flash-lite")
    ap.add_argument("--delay", type=float, default=env_delay,
                    help=f"giây giữa hai request (mặc định {DEFAULT_DELAY:g}, hoặc biến REQUEST_DELAY)")
    ap.add_argument("--timeout", type=float, default=env_timeout,
                    help=f"giây tối đa chờ MỖI lần gọi Gemini (mặc định {DEFAULT_TIMEOUT:g}, hoặc biến REQUEST_TIMEOUT)")
    ap.add_argument("--switch-after", type=int, default=DEFAULT_SWITCH_AFTER,
                    help=f"số lần lỗi liên tiếp thì chuyển sang cặp (key, model) kế (mặc định {DEFAULT_SWITCH_AFTER})")
    ap.add_argument("--cooldown", type=float, default=DEFAULT_COOLDOWN,
                    help=f"giây một cặp nghỉ sau khi báo hết quota ngày (mặc định {DEFAULT_COOLDOWN:g} = 15 phút)")
    ap.add_argument("--peak-wait", type=float, default=DEFAULT_PEAK_WAIT,
                    help=f"giây một model nghỉ khi máy chủ báo quá tải 503/504 (mặc định {DEFAULT_PEAK_WAIT:g} = 5 phút)")
    ap.add_argument("--peak-retries", type=int, default=DEFAULT_PEAK_RETRIES,
                    help=f"số đợt quá tải liên tiếp cho một request trước khi bỏ qua trang (mặc định {DEFAULT_PEAK_RETRIES})")
    ap.add_argument("--max-runtime", type=float, default=0,
                    help="tổng thời gian chạy tối đa (giây); chạm mức này thì dừng êm, gộp file, exit 0 "
                         "(0 = không giới hạn; GitHub Actions dùng 20400)")
    ap.add_argument("--retries", type=int, default=DEFAULT_RETRIES,
                    help="số lần thử lại khi bị 429 theo phút hoặc lỗi mạng (khi không còn cặp nào để chuyển)")
    ap.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    ap.add_argument("--contrast", type=float, default=DEFAULT_CONTRAST,
                    help="hệ số ImageEnhance.Contrast (1.0 = giữ nguyên)")
    ap.add_argument("--no-autocontrast", action="store_true", help="tắt bước kéo giãn histogram")
    ap.add_argument("--chu-de", default="", help='chủ đề sách để Gemini đọc đúng thuật ngữ, ví dụ "nội tiết"')
    ap.add_argument("--split", action="store_true", help="chia mỗi sách thành nhiều file theo chương (tiêu đề H1)")
    ap.add_argument("--no-join", action="store_true", help="không nối đoạn văn bị cắt giữa hai trang")
    ap.add_argument("--force", action="store_true", help="làm lại từ đầu, xóa tiến độ cũ của sách")
    ap.add_argument("--merge-only", action="store_true", help="chỉ gộp lại từ các trang đã có, không gọi API")
    ap.add_argument("--fix-existing", action="store_true",
                    help="sửa và gộp Markdown cũ trong out/.pages mà không cần PDF hoặc API key")
    ap.add_argument("--dry-run", action="store_true",
                    help="chỉ báo cáo thay đổi dự kiến khi dùng --fix-existing")
    ap.add_argument("--no-backup", action="store_true",
                    help="không sao lưu file gốc khi dùng --fix-existing")
    ap.add_argument("--no-heading-fix", action="store_true",
                    help="không chuẩn hóa heading khi gộp hoặc sửa Markdown cũ")
    ap.add_argument("--no-toc", action="store_true",
                    help="bỏ qua mục lục, chỉ dùng quy tắc heading dự phòng")
    ap.add_argument("--toc-threshold", type=float, default=TOC_THRESHOLD,
                    help=f"ngưỡng so khớp heading/TOC (mặc định {TOC_THRESHOLD:g})")
    ap.add_argument("--test", action="store_true",
                    help="thử sách đầu tiên (mặc định 3 trang đầu), in ra màn hình và lưu ảnh đã xử lý trong output/.debug/")
    ap.add_argument("--list-models", action="store_true", help="liệt kê model dùng được với key rồi thoát")
    return ap.parse_args()


def main() -> int:
    start = time.monotonic()
    common.load_project_env()
    args = parse_args()
    args.watermark_patterns = load_watermark_patterns()
    deadline = start + args.max_runtime if args.max_runtime and args.max_runtime > 0 else None

    if args.fix_existing:
        out_dir, out_default = common.resolve_dir("process_book_output", DEFAULT_OUT, args.out)
        common.announce_default_dirs([("process_book_output", out_default, out_dir)])
        if not 0 <= args.toc_threshold <= 1:
            log("--toc-threshold phải nằm trong khoảng 0-1.")
            return 2
        return fix_existing(out_dir, args)
    if not 0 <= args.toc_threshold <= 1:
        log("--toc-threshold phải nằm trong khoảng 0-1.")
        return 2

    if args.list_models:
        client = get_client(get_keys(args.keys)[0], args.timeout, API_BETA)
        log("Model hỗ trợ generateContent với key của bạn:")
        for m in client.models.list():
            actions = getattr(m, "supported_actions", None) or []
            name = getattr(m, "name", "") or ""
            if "generateContent" in actions and "gemini" in name.lower():
                log("  " + name.replace("models/", ""))
        return 0

    targets, in_default = common.resolve_inputs("process_book_input", DEFAULT_IN, args.input)
    out_dir, out_default = common.resolve_dir("process_book_output", DEFAULT_OUT, args.out)
    common.announce_default_dirs([
        ("process_book_input", in_default, ", ".join(map(str, targets))),
        ("process_book_output", out_default, out_dir),
    ])
    pdfs = find_pdfs(targets, args.book)
    if not pdfs:
        log(f"Không thấy file PDF nào ở: {', '.join(map(str, targets))}"
            + (f" (lọc theo '{args.book}')" if args.book else ""))
        return 2
    if args.test:
        pdfs = pdfs[:1]

    models = priority_process_models(parse_list(args.model))
    args.redo_set = set(parse_list(args.redo_models))
    args.vocab_set = quality_check.load_vocab(args.vocab)
    paid_key = (os.environ.get("GEMINI_PAID_API_KEY") or "").strip().strip("\"'")
    allow_paid = args.allow_paid or (os.environ.get("ALLOW_PAID", "").strip().lower() in ("1", "true", "yes"))
    if allow_paid and not paid_key and not args.merge_only:
        log("⚠ Có --allow-paid nhưng chưa đặt GEMINI_PAID_API_KEY: bỏ qua key trả phí.")
    groq = None
    groq_keys = groq_client.parse_list(os.environ.get("GROQ_API_KEYS"))
    if groq_keys and not args.no_groq and not args.merge_only:
        groq = groq_client.GroqPool(groq_keys, groq_client.parse_list(os.environ.get("GROQ_MODELS")) or None,
                                    args.timeout, log=log)
    keys: list[str] = []
    transcriber = None
    if not args.merge_only:
        keys = get_keys(args.keys)
        user_text = "Chép trang sách trong ảnh sang Markdown theo đúng các quy tắc."
        topic = ""
        if args.chu_de.strip():
            topic = render_prompt("process_topic", topic=args.chu_de.strip())
        transcriber = Transcriber(keys, models, SYSTEM_PROMPT, user_text + topic, topic, args.timeout,
                                  args.retries, args.delay, args.switch_after, args.cooldown, deadline,
                                  args.peak_wait, args.peak_retries, args.lite_pages,
                                  paid_key if allow_paid else "", args.paid_model, args.paid_max_pages,
                                  args.paid_delay, groq)

    pairs = f" | {len(keys)} key x {len(models)} model = {len(keys) * len(models)} cặp" if keys else ""
    runtime = f" | tối đa chạy {args.max_runtime / 60:.0f} phút" if deadline else ""
    if args.merge_only or not paid_key:
        paid_txt = ""
    elif allow_paid:
        paid_txt = f" | key trả phí: BẬT ({args.paid_model}, tối đa {args.paid_max_pages} trang)"
    else:
        paid_txt = " | key trả phí: có nhưng TẮT (thêm --allow-paid để bật)"
    runtime += paid_txt
    if groq is not None:
        runtime += f" | Groq dự phòng RECITATION: {len(groq_keys)} key"
    log(f"{len(pdfs)} sách | model: {', '.join(models)}{pairs} | {args.pages_per_req} trang/request"
        f" | nghỉ {args.delay:g}s/request | tối đa {args.timeout:g}s/lần gọi | chuyển cặp sau {args.switch_after} lỗi"
        f" | {args.dpi} DPI{runtime} | kết quả: {out_dir}")
    if args.test:
        log("Chế độ thử: không lưu tiến độ hoặc Markdown; ảnh sau xử lý được lưu trong output/.debug/.")

    results = []
    try:
        for pdf in pdfs:
            r = process_book(pdf, args, out_dir, transcriber)
            results.append(r)
            if r["quota_stop"]:
                log("\n⚠ Mọi cặp (key, model) đều đã khóa cứng vì hết quota ngày. Tiến độ đã lưu và file đã gộp; "
                    "chạy lại sau để làm tiếp.\n"
                    "  Quota theo ngày thường reset lúc nửa đêm giờ Thái Bình Dương "
                    "(khoảng 14-15h giờ Việt Nam). Thêm key (Project khác) hoặc model dự phòng để chạy được nhiều hơn.")
                if paid_key and not allow_paid:
                    log("  Bạn có GEMINI_PAID_API_KEY: chạy lại với --allow-paid nếu muốn dùng khi hết quota miễn phí.")
                elif transcriber is not None and transcriber.paid is not None and transcriber.paid_pages >= transcriber.paid_max_pages:
                    log(f"  Đã chạm trần {transcriber.paid_max_pages} trang cho key trả phí (--paid-max-pages).")
                break
            if r["runtime_stop"]:
                log(f"\n⏱ Đã chạm giới hạn --max-runtime ({args.max_runtime:g}s). Dừng êm: tiến độ đã lưu và file đã gộp; "
                    "chạy lại để làm tiếp.")
                break
    except FatalError as e:
        msg = str(e)
        log(f"\n✘ Lỗi không thể tự khắc phục: {msg}")
        low = msg.lower()
        if "not found" in low or "404" in low:
            log("  Gợi ý: tên model sai hoặc đã ngừng. Chạy: uv run process_book.py --list-models "
                "rồi dùng --model hoặc đặt GEMINI_MODEL trong .env")
        elif "api key" in low or "403" in low or "401" in low or "permission" in low:
            log("  Gợi ý: kiểm tra lại GEMINI_API_KEYS / GEMINI_API_KEY (tạo ở https://aistudio.google.com/apikey).")
        return 2
    except KeyboardInterrupt:
        log("\nĐã dừng. Các trang đã xong đã được lưu, chạy lại để làm tiếp.")
        return 130
    finally:
        if transcriber is not None and transcriber.paid is not None and transcriber.paid_reqs:
            log("\n" + transcriber.paid_note())

    gq = [(r["name"], r["recitation_groq"]) for r in results if r.get("recitation_groq")]
    stuck = [(r["name"], r["recitation_stuck"]) for r in results if r.get("recitation_stuck")]
    if (gq or stuck) and not args.test:
        log("\n=== RECITATION: tổng kết phiên chạy ===")
        for nm, pg in gq:
            log(f"  ⚠ {nm}: {len(pg)} trang do Groq Vision chép, nên kiểm tra lại dấu tiếng Việt: {fmt_ranges(pg)}")
        for nm, pg in stuck:
            log(f"  ⛔ {nm}: {len(pg)} trang chưa chép được (mọi model từ chối): {fmt_ranges(pg)}")
    if args.test:
        return 0
    if any(r["quota_stop"] or r["runtime_stop"] for r in results):
        return 0  # dừng có chủ đích (hết quota ngày / hết giờ): tiến độ đã lưu, không coi là lỗi
    bad = any(r["failed"] or r["missing"] or r["skipped"] for r in results)
    log("\nXong." if not bad else "\nXong, nhưng còn trang chưa hoàn tất (xem cảnh báo ở trên).")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("\nĐã dừng.")
        sys.exit(130)
