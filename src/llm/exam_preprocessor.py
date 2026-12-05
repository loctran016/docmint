from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
  import readline  # noqa: F401
except ImportError:
  pass

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
  sys.path.insert(0, str(ROOT_DIR))

import difflib
import hashlib
import random
from collections import Counter
import json
import time
from dataclasses import asdict, dataclass, field, replace
import os
import re
import unicodedata
from typing import Any, Optional
import pymupdf as fitz

from src.core import common
from src.core.pdf_utils import PDFError, open_pdf
from src.core.quality_check import clean_exam_text
from src.core.quality_check import normalize_nfc as _normalize_nfc
from src.core.quality_check import slugify_vi as _slugify_vi
from src.core.ai_client import (
    classify_gemini_error,
    extract_clean_json,
    parse_list,
)
from src.llm.exam_logging import (
    cache_write_lock,
    current_logger,
    log_cache_event,
    log_print,
    log_prompt,
    terminal_prompt,
)

print = log_print

ROOT_DIR = common.REPO_ROOT
CONFIG_DIR = common.CONFIG_DIR
WORKSPACE_DIR = common.WORKSPACE_DIR
DEFAULT_IMG_DIR = common.EXAM_IMG_DIR

# --- REGEX PATTERNS ---
SECTION_MAP = {
    r"giải\s+phẫu": 1,
    r"giải\s+phẫu\s*bệnh": 2,
    r"(?:mô\s*)?phôi": 3,
    r"sinh\s+lý(?!\s*bệnh)": 4,
    r"sinh\s+lý\s*bệnh": 5,
    r"dược\s+lý|thuốc": 6,
}

SHARED_CTX_RE = re.compile(
    r"^(\d+)\s*câu\s*tiếp\s*theo\s*[:\-]\s*(.+)", re.IGNORECASE
)
SHARED_IMG_RE = re.compile(
    r"^Hình\s*chung\s*câu\s*([\d,\s\-và]+)\s*[:\-]?", re.IGNORECASE
)
Q_START_RE = re.compile(r"^(?:Câu\s*)?(\d+)\s*[:.,]\s*(.+)", re.IGNORECASE)
OPT_START_RE = re.compile(r"^([A-D])\s*[.)]\s*(.*)", re.IGNORECASE)

HEADER_FOOTER_RE = re.compile(
    r"^(?:Lưu hành nội bộ|Câu lạc bộ Bồ Câu Xanh.*|Tủ Sách Khoa Y|"
    r"S\.E\.E\. CLUB.*|Tổng hợp.*|From\s*:.*)$",
    re.IGNORECASE,
)
NOISE_SPLIT_RE = re.compile(
    r"(https?://|Giới thiệu về đoạn trích|Lưu hành nội bộ)",
    re.IGNORECASE,
)
ENGLISH_SNIPPET_RE = re.compile(r"^(?:[A-Za-z0-9(),.;:'\"/\-]+\s+){12,}")

IMAGE_HINT_RE = re.compile(
    r"(hình\s*(?:dưới|bên|sau|trên|\d)|siêu âm|sơ đồ|biểu đồ|"
    r"x[\s\-]?quang|\bct\b|\bmri\b|tiêu bản|mũi tên)",
    re.IGNORECASE,
)

# Bắt ý định tính toán thực sự (kể cả cặp cân nặng + chiều cao để tính BMI)
MATH_INTENT_RE = re.compile(
    r"(tính\b|bao nhiêu\s*(?:g|gam|kg|kcal|ml|lít|%|nhịp|lần|tuần|tháng)|"
    r"chuyển hóa cơ bản|\bbmi\b|nhịp tim tối đa|tổng năng lượng|"
    r"chiếm bao nhiêu|tỷ lệ|xác suất|kiểu gen|tần số alen|"
    r"(?:cân nặng|nặng)\s*\d+(?:[.,]\d+)?\s*kg.*(?:chiều cao|cao)\s*\d|"
    r"(?:chiều cao|cao)\s*\d+(?:[.,]\d+)?\s*m.*(?:cân nặng|nặng)\s*\d)",
    re.IGNORECASE,
)

CLINICAL_RE = re.compile(
    r"(bệnh nhân|\bbn\b|\b(?:nam|nữ|ông|bà|cô|anh|chú|bác|cụ|trẻ|bé)\b\s*,?\s*\d*\s*tuổi|"
    r"vào viện|nhập viện|khám thấy|tiền căn|xét nghiệm|hồi sức|xử trí|chẩn"
    r" đoán)",
    re.IGNORECASE,
)


@dataclass
class QuestionItem:
  id: str
  q_num: str
  stem: str
  options: list[str] = field(default_factory=list)
  raw_key: Optional[str] = None
  student_note: str = ""
  hint_group: Optional[int] = None
  has_image: bool = False
  image_path: Optional[str] = None
  bucket: str = "direct_recall"
  page_idx: int = 0
  page_has_img: bool = False
  # Dùng cho bước rà soát trích xuất (không đi vào payload giải đề)
  colored_fragments: list[str] = field(default_factory=list)
  colored_opt_idx: list[int] = field(default_factory=list)
  # True khi nội dung đã được rà soát/sửa -> cache NotebookLM cũ (theo id) không còn tin được
  reviewed: bool = False


def save_page_snapshot(
    doc: fitz.Document, page_idx: int, out_dir: str | Path, q_id: str
) -> str:
  """Render ảnh trang PDF cho câu hỏi có hình ảnh (image_pipeline)."""
  out_path = Path(out_dir)
  out_path.mkdir(parents=True, exist_ok=True)
  img_file = out_path / f"{q_id}_p{page_idx + 1}.png"
  if not img_file.exists():
    pix = doc[page_idx].get_pixmap(dpi=150)
    pix.save(str(img_file))
  return str(img_file)


def _is_watermark(span: dict) -> bool:
  size = span.get("size", 11)
  color = span.get("color", 0)
  r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
  is_faint_gray = (r > 175 and g > 175 and b > 175) and not (
      r == 255 and g == 255 and b == 255
  )
  return size > 22 or is_faint_gray


def _is_highlighted_color(color_int: int) -> bool:
  r, g, b = (color_int >> 16) & 255, (color_int >> 8) & 255, color_int & 255
  return max(r, g, b) - min(r, g, b) > 45 and max(r, g, b) > 100


def _extract_clean_lines(doc: fitz.Document) -> list[dict]:
  extracted = []
  for page_idx, page in enumerate(doc):
    has_page_img = len(page.get_images(full=True)) > 0
    blocks = page.get_text("dict")["blocks"]
    positioned_blocks = sorted(
        (b for b in blocks if b["type"] == 0),
        key=lambda b: (round(b["bbox"][1] / 8), b["bbox"][0]),
    )
    for b in positioned_blocks:
      for line in sorted(b["lines"], key=lambda ln: (ln["bbox"][1], ln["bbox"][0])):
        parts, has_color = [], False
        for span in sorted(line["spans"], key=lambda sp: sp["bbox"][0]):
          if _is_watermark(span):
            continue
          txt = span["text"]
          if txt.strip():
            parts.append(txt)
            if _is_highlighted_color(span.get("color", 0)):
              has_color = True
        full_line = clean_exam_text("".join(parts).strip())
        if full_line:
          extracted.append({
              "text": full_line,
              "colored": has_color,
              "page": page_idx,
              "page_has_img": has_page_img,
          })
  return extracted


def _finalize_question(
    q: QuestionItem,
    doc: Optional[fitz.Document],
    img_out_dir: str | Path,
    shared_img_map: dict[str, int],
) -> None:
  """Chốt nhận diện hình ảnh trên toàn bộ stem đã ghép đủ và xuất ảnh trang PDF."""
  q.stem = clean_exam_text(re.sub(r"\s+", " ", q.stem).strip())
  q.options = [clean_exam_text(re.sub(r"\s+", " ", opt).strip()) for opt in q.options]
  q.student_note = clean_exam_text(q.student_note)
  q.id = _normalize_nfc(q.id)

  if q.q_num in shared_img_map:
    q.has_image = True
    q.page_idx = shared_img_map[q.q_num]
  elif q.page_has_img and IMAGE_HINT_RE.search(q.stem):
    q.has_image = True

  if q.has_image and doc is not None and not q.image_path:
    q.image_path = save_page_snapshot(doc, q.page_idx, img_out_dir, q.id)


def parse_questions(
    lines: list[dict],
    doc: Optional[fitz.Document] = None,
    img_out_dir: str | Path = DEFAULT_IMG_DIR,
) -> list[QuestionItem]:
  questions: list[QuestionItem] = []
  curr_q: Optional[QuestionItem] = None
  curr_group: Optional[int] = None
  shared_ctx: str = ""
  shared_remaining: int = 0
  shared_img_map: dict[str, int] = {}

  for row in lines:
    text = NOISE_SPLIT_RE.split(row["text"])[0].strip()
    if (
        not text
        or text.isdigit()
        or HEADER_FOOTER_RE.match(text)
        or ENGLISH_SNIPPET_RE.match(text)
    ):
      continue

    # 1. Tiêu đề phân môn (GIẢI PHẪU, SINH LÝ, DƯỢC LÝ...)
    clean_sec = text.rstrip(":").strip()
    if len(clean_sec.split()) <= 6:
      matched_sec = False
      for pat, grp_id in SECTION_MAP.items():
        if re.fullmatch(pat, clean_sec, re.IGNORECASE):
          curr_group = grp_id
          matched_sec = True
          break
      if matched_sec:
        continue

    # 2. Dòng dẫn hình chung ("Hình chung câu 102, 103:")
    m_simg = SHARED_IMG_RE.match(text)
    if m_simg:
      for num in re.findall(r"\d+", m_simg.group(1)):
        shared_img_map[num] = row["page"]
      continue

    # 3. Chùm câu hỏi ("4 câu tiếp theo: ...")
    m_shared = SHARED_CTX_RE.match(text)
    if m_shared:
      shared_remaining = int(m_shared.group(1))
      shared_ctx = m_shared.group(2).strip()
      continue

    # 4. Bắt đầu câu hỏi mới
    m_q = Q_START_RE.match(text)
    if m_q:
      if curr_q:
        _finalize_question(curr_q, doc, img_out_dir, shared_img_map)
        questions.append(curr_q)
      q_num, stem_part = m_q.group(1), m_q.group(2).strip()
      if shared_remaining > 0:
        stem_part = f"[{shared_ctx}] {stem_part}"
        shared_remaining -= 1
      curr_q = QuestionItem(
          id=f"Q{q_num}_{len(questions) + 1}",
          q_num=q_num,
          stem=stem_part,
          hint_group=curr_group,
          page_idx=row["page"],
          page_has_img=row["page_has_img"],
      )
      continue

    if not curr_q:
      continue

    # 5. Bắt đầu đáp án A/B/C/D
    m_opt = OPT_START_RE.match(text)
    if m_opt:
      letter, opt_body = m_opt.group(1).upper(), m_opt.group(2).strip()
      # Không tách phần đề/lựa chọn thành student_note; chỉ ghi chú thực tế mới nằm ở đây.
      curr_q.options.append(f"{letter}. {opt_body}")
      if row["colored"]:
        curr_q.colored_opt_idx.append(len(curr_q.options) - 1)
        if not curr_q.raw_key:
          curr_q.raw_key = letter
    else:
      if curr_q.options:
        curr_q.options[-1] = f"{curr_q.options[-1]} {text}".strip()
        if row["colored"]:
          last_idx = len(curr_q.options) - 1
          if last_idx in curr_q.colored_opt_idx:
            # Dòng mở đầu option cũng có màu -> cả option là đáp án (xuống dòng).
            if not curr_q.raw_key:
              curr_q.raw_key = curr_q.options[-1][0]
          else:
            # Chỉ dòng nối có màu -> nhiều khả năng là ghi chú, KHÔNG coi là đáp án.
            curr_q.colored_fragments.append(text)
      else:
        curr_q.stem = f"{curr_q.stem} {text}".strip()
        if row["colored"]:
          curr_q.colored_fragments.append(text)

  if curr_q:
    _finalize_question(curr_q, doc, img_out_dir, shared_img_map)
    questions.append(curr_q)
  return questions


# ---------------------------------------------------------------------------
# AI REVIEW (Gemini Flash): rà soát & sửa lỗi sau khi parse
# ---------------------------------------------------------------------------
REVIEW_PROMPT_VERSION = "2026-11-v3"
REVIEW_DPI = 110
REVIEW_CHUNK_SIZE = 30
REVIEW_RETRY_DELAYS = (5.0, 15.0, 45.0, 90.0, 180.0)
REVIEW_MIN_SIMILARITY = 0.6
EMPTY_ANSWER_TEXT = "đáp án trống"

_REVIEW_OPT_RE = re.compile(r"^\s*([A-D])\s*[.)]\s*(.*)$", re.S)
_NUM_TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)?")
_UNIT_TOKEN_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(mg|mcg|µg|μg|kg|g|ml|dl|l|mmhg|mmol|mol|meq|iu|ui|"
    r"cm|mm|m|%|kcal|gam|lít|giờ|phút|ngày|tuần|tháng|tuổi|năm)(?!\w)",
    re.IGNORECASE,
)


REVIEW_SYSTEM_PROMPT = """\
Bạn là người hiệu đính đề thi trắc nghiệm y khoa tiếng Việt. Đề do sinh viên \
hồi tưởng, được trích từ PDF bằng parser tự động nên có lỗi trích xuất. \
Nhiệm vụ: CHỈ sửa lỗi trích xuất và lỗi chính tả. Tuyệt đối không thay đổi \
nội dung chuyên môn.

Đầu vào: (1) JSON các câu đã parse gồm source_id, q_num, stem, options, \
student_note, colored_fragments, anomalies; (2) ảnh trang PDF gốc (nếu có) \
để đối chiếu.

ĐƯỢC PHÉP SỬA:
1. Lỗi chính tả, thiếu/sai dấu tiếng Việt, ký tự rác do OCR/trích xuất, \
khoảng trắng thừa, chữ bị tách hoặc dính rõ ràng.
2. Chữ bị đè chồng chéo (hai lớp chữ chồng lên nhau làm text bị lẫn ký tự): \
đối chiếu ảnh trang để khôi phục lớp chữ thuộc đề chính (chữ in, thường màu \
đen). Nếu không xác định chắc chắn thì KHÔNG đoán: giữ nguyên và ghi vào flags.
3. Ghi chú không thuộc đề (chữ màu đỏ/màu khác, chữ viết tay, bình luận, \
"đáp án là...", lời giải thích của sinh viên) bị lẫn vào stem hoặc options: \
cắt khỏi stem/options và chuyển nguyên văn (chỉ sửa chính tả) vào \
student_note. colored_fragments chỉ là gợi ý, không phải bằng chứng tuyệt đối.
4. Câu bị ghép (ví dụ câu 59 và câu 60 thành một câu; có nhiều hơn 4 lựa \
chọn; nội dung chứa số thứ tự của câu kế tiếp): tách thành các câu riêng, \
mỗi câu có q_num đúng theo đề.
5. Lựa chọn A/B/C/D có nội dung trống: điền đúng chuỗi \
"đáp án trống".

NGHIÊM CẤM:
- Không tra cứu, không dùng kiến thức ngoài, không bịa hay thêm thông tin, \
số liệu, tên thuốc, thuật ngữ, lựa chọn mới.
- Không sửa nội dung cho "đúng kiến thức y khoa": đề hồi tưởng có thể sai, \
hãy giữ nguyên ý.
- Không đổi số liệu, đơn vị, chữ cái/thứ tự lựa chọn; không suy luận hay chọn \
đáp án đúng.
- Không viết lại câu cho hay hơn, không dịch, không rút gọn.
- Không tự xử lý các lựa chọn giống hệt nhau (hệ thống tự xử lý sau).
- Không chắc thì không sửa, ghi vào flags.

ĐẦU RA: chỉ JSON hợp lệ, không markdown, không giải thích ngoài JSON:
{"fixes":[{"source_id":"...","items":[{"q_num":"59","stem":"...",\
"options":["A. ...","B. ...","C. ...","D. ..."],"student_note":""}],\
"changes":["mô tả ngắn từng thay đổi"],"flags":["điểm nghi ngờ chưa sửa"]}]}
- Chỉ liệt kê câu CÓ sửa hoặc có flags. Câu không có vấn đề thì KHÔNG đưa vào.
- items có 1 phần tử = sửa tại chỗ (q_num giữ nguyên); từ 2 phần tử = tách \
câu (phần tử đầu giữ q_num gốc). Nếu chỉ có flags mà không sửa: "items": null.
- Mỗi option có dạng "A. nội dung".
- student_note: chỉ phần note MỚI tách ra từ câu này ("" nếu không có).
"""


DUPLICATE_ANSWER_TEXT = "đáp án trùng"


def _dup_key(body: str) -> str:
  """Chuẩn hóa NHẸ để so 'trùng hoàn toàn' (không bỏ dấu câu giữa chữ/số)."""
  return re.sub(r"\s+", " ", body).strip().casefold().rstrip(".;, ")


def mark_duplicate_options(questions: list[QuestionItem]) -> list[dict[str, Any]]:
  """Hai lựa chọn trùng hoàn toàn: giữ 1, các bản còn lại đổi thành 'đáp án trùng'.

  Giữ lại lựa chọn đang được đánh dấu là đáp án (raw_key) nếu nó thuộc nhóm trùng,
  nếu không thì giữ lựa chọn đứng trước. Xử lý bằng quy tắc, không dùng AI.
  """
  empty_key = _dup_key(EMPTY_ANSWER_TEXT)
  dup_prefix = _dup_key(DUPLICATE_ANSWER_TEXT)
  entries: list[dict[str, Any]] = []
  for q in questions:
    groups: dict[str, list[int]] = {}
    for i, opt in enumerate(q.options):
      key = _dup_key(opt[3:])
      if key and key != empty_key and not key.startswith(dup_prefix):
        groups.setdefault(key, []).append(i)
    before = _snap(q)
    changes: list[str] = []
    for idxs in groups.values():
      if len(idxs) < 2:
        continue
      keep = next(
          (i for i in idxs if q.raw_key and q.options[i][:1] == q.raw_key), idxs[0]
      )
      for i in idxs:
        if i != keep:
          letter = q.options[i][:1]
          keep_letter = q.options[keep][:1]
          q.options[i] = f"{letter}. {DUPLICATE_ANSWER_TEXT} với {keep_letter}"
          changes.append(
              f"lựa chọn {letter} trùng hoàn toàn với {keep_letter} → "
              f"'{DUPLICATE_ANSWER_TEXT} với {keep_letter}'"
          )
    if changes:
      q.reviewed = True
      entries.append({"type": "duplicate", "source_id": q.id, "changes": changes,
                      "before": before, "after": [_snap(q)]})
  return entries


def _review_enabled(flag: Optional[bool]) -> bool:
  if flag is not None:
    return flag
  value = os.getenv("EXAM_PREPROCESS_AI_REVIEW", "1").strip().lower()
  return value not in {"0", "false", "no", "off"}


def _review_model() -> str:
  return os.getenv("EXAM_REVIEW_GEMINI_MODEL", "").strip() or "gemini-3.8-flash"


def _review_fallback_model() -> str:
  return os.getenv("EXAM_REVIEW_GEMINI_FALLBACK_MODEL", "").strip()


def _review_keys() -> list[str]:
  return parse_list(
      os.getenv("GEMINI_API_KEYS", "") + "," + os.getenv("GEMINI_API_KEY", "")
  )


def _cmp_norm(text: str) -> str:
  """Khóa so sánh: bỏ dấu tiếng Việt, hoa/thường, ký tự không phải chữ/số."""
  text = unicodedata.normalize("NFD", text or "").replace("đ", "d").replace("Đ", "D")
  text = "".join(ch for ch in text if not unicodedata.combining(ch))
  return re.sub(r"\W+", "", text.casefold())


def _coverage(new: str, old: str) -> float:
  """Tỉ lệ ký tự của `new` có mặt (đúng thứ tự) trong `old`."""
  a, b = _cmp_norm(new), _cmp_norm(old)
  if not a:
    return 1.0
  if not b:
    return 0.0
  matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
  return sum(block.size for block in matcher.get_matching_blocks()) / len(a)


def _numeric_signature(parts: list[str]) -> tuple[Counter, Counter]:
  """Đa tập các số, và các cặp (số, đơn vị y khoa) xuất hiện trong văn bản."""
  nums: Counter = Counter()
  pairs: Counter = Counter()
  for part in parts:
    nums.update(n.replace(",", ".") for n in _NUM_TOKEN_RE.findall(part))
    for number, unit in _UNIT_TOKEN_RE.findall(part):
      pairs[(number.replace(",", "."), unit.casefold())] += 1
  return nums, pairs


def _tidy(text: Any) -> str:
  text = re.sub(r"\s+", " ", str(text or "")).strip()
  return (clean_exam_text(text) or "").strip()


def _merge_notes(old: str, new: str) -> str:
  parts = [p for p in (old.strip(), new.strip()) if p]
  if len(parts) == 2 and _cmp_norm(parts[1]) in _cmp_norm(parts[0]):
    parts = parts[:1]
  return " | ".join(parts)


def _detect_anomalies(
    q: QuestionItem, prev_num: Optional[int], next_num: Optional[int]
) -> list[str]:
  """Gợi ý cơ học (không phải kết luận) để AI chú ý."""
  out: list[str] = []
  try:
    n: Optional[int] = int(q.q_num)
  except ValueError:
    n = None
  if n is not None:
    if prev_num is not None and prev_num != n - 1:
      out.append(f"số thứ tự nhảy: câu trước là {prev_num}, câu này là {n}")
    if next_num is not None and next_num != n + 1:
      out.append(f"số thứ tự nhảy: câu này là {n}, câu sau là {next_num}")
    blob = " ".join([q.stem, *q.options])
    if re.search(rf"(?:^|\s)(?:Câu\s*)?{n + 1}\s*[:.,]\s+\S", blob, re.I):
      out.append(f"nội dung có dấu hiệu chứa câu {n + 1} (nghi câu bị ghép)")
  if len(q.options) != 4:
    out.append(f"có {len(q.options)} lựa chọn (thường là 4)")
  letters = [o[:1] for o in q.options]
  if letters != list("ABCD")[: len(letters)]:
    out.append(f"thứ tự lựa chọn bất thường: {''.join(letters)}")
  for opt in q.options:
    if not opt[3:].strip():
      out.append(f"lựa chọn {opt[:1]} trống")
  if q.colored_fragments:
    out.append("có đoạn chữ màu nghi là ghi chú (trong đề hoặc dòng nối của option)")
  return out


def _review_chunks(questions: list[QuestionItem]) -> list[list[QuestionItem]]:
  chunks: list[list[QuestionItem]] = []
  cur: list[QuestionItem] = []
  for q in questions:
    if len(cur) >= REVIEW_CHUNK_SIZE:
      chunks.append(cur)
      cur = []
    cur.append(q)
  if cur:
    chunks.append(cur)
  return chunks


def _render_pages(doc: Optional[fitz.Document], pages: list[int]) -> list[bytes]:
  out: list[bytes] = []
  if doc is None:
    return out
  for p in pages:
    if not 0 <= p < len(doc):
      continue
    try:
      out.append(doc[p].get_pixmap(dpi=REVIEW_DPI).tobytes("png"))
    except Exception as exc:  # noqa: BLE001
      raise RuntimeError(f"Không render được trang {p + 1}: {exc}") from exc
  return out


def _request_review_model(
    system: str, user_text: str, pngs: list[bytes], model: str, key: str
) -> str:
  from google import genai
  from google.genai import types

  client = genai.Client(api_key=key)
  contents: list[Any] = [
      types.Part.from_bytes(data=b, mime_type="image/png") for b in pngs
  ]
  contents.append(user_text)
  resp = client.models.generate_content(
      model=model,
      contents=contents,
      config=types.GenerateContentConfig(
          system_instruction=system,
          response_mime_type="application/json",
          temperature=0.1,
      ),
  )
  return resp.text or ""


def _gemini_error_code(exc: Exception) -> str:
  for attr in ("code", "status_code"):
    value = getattr(exc, attr, None)
    if value is not None:
      return str(value)
  match = re.search(
      r"\b(?:HTTP\s*)?([45]\d{2})\b", str(exc), re.IGNORECASE
  )
  if match:
    return match.group(1)
  text = str(exc).upper()
  if "UNAVAILABLE" in text:
    return "503"
  if "INTERNAL" in text or "INTERNAL SERVER ERROR" in text:
    return "500"
  return classify_gemini_error(exc)


def _is_quota_error(exc: Exception) -> bool:
  return bool(re.search(
      r"\bquota\b|daily limit|per[- ]day|quota exceeded",
      str(exc),
      re.IGNORECASE,
  ))


def _call_review_model(
    system: str,
    user_text: str,
    pngs: list[bytes],
    model: str,
    keys: list[str],
    fallback_model: Optional[str] = None,
) -> str:
  """Retry lỗi máy chủ và chỉ đổi key khi lỗi xác thực hoặc quota."""
  if not keys:
    raise ValueError("Chưa cấu hình Gemini API key cho bước rà soát.")

  backup = fallback_model if fallback_model is not None else _review_fallback_model()
  models = [model]
  if backup and backup != model:
    models.append(backup)
  retries = len(REVIEW_RETRY_DELAYS) + 1
  last_exc: Optional[Exception] = None

  for model_index, current_model in enumerate(models):
    key_index = 0
    rotated_keys: set[int] = set()
    for attempt in range(1, retries + 1):
      key = keys[key_index]
      try:
        response = _request_review_model(
            system, user_text, pngs, current_model, key
        )
        print(
            f"[Gemini Flash - Rà soát PDF] lần thử {attempt}/{retries} "
            f"thành công | mã lỗi=không | chờ 0s | model={current_model}",
            flush=True,
        )
        return response
      except Exception as exc:  # noqa: BLE001
        last_exc = exc
        error_code = _gemini_error_code(exc)
        key_error = error_code in {"401", "403"} or (
            error_code == "429" and _is_quota_error(exc)
        )
        retry_same_key = error_code in {"429", "500", "503", "504"}
        if error_code == "429" and not key_error:
          retry_same_key = True
        if error_code == "UNAVAILABLE":
          retry_same_key = True

        if key_error:
          rotated_keys.add(key_index)
          next_key = next(
              (
                  index for index in range(len(keys))
                  if index not in rotated_keys
              ),
              None,
          )
          if next_key is not None and attempt < retries:
            key_index = next_key
            print(
                f"[Gemini Flash - Rà soát PDF] lần thử {attempt}/{retries} "
                f"thất bại | mã lỗi={error_code} | chờ 0s, xoay key | "
                f"model={current_model}",
                flush=True,
            )
            continue
        elif retry_same_key and attempt < retries:
          delay = random.uniform(
              REVIEW_RETRY_DELAYS[attempt - 1] * 0.8,
              REVIEW_RETRY_DELAYS[attempt - 1] * 1.2,
          )
          print(
              f"[Gemini Flash - Rà soát PDF] lần thử {attempt}/{retries} "
              f"thất bại | mã lỗi={error_code} | chờ {delay:.1f}s | "
              f"model={current_model}",
              flush=True,
          )
          time.sleep(delay)
          continue

        print(
            f"[Gemini Flash - Rà soát PDF] lần thử {attempt}/{retries} "
          f"thất bại | mã lỗi={error_code} | chờ 0s | "
          f"{'hết số lần thử/key' if key_error or retry_same_key else 'không retry lỗi này'} | "
            f"model={current_model}",
            flush=True,
        )
        break

    if model_index + 1 < len(models):
      print(
          f"[Gemini Flash - Rà soát PDF] chuyển sang model dự phòng "
        f"{models[model_index + 1]} sau lần thử {attempt}/{retries} với "
          f"model={current_model}",
          flush=True,
      )

  raise RuntimeError(
      f"Gemini review lỗi sau khi thử các model {', '.join(models)}: {last_exc}"
  ) from last_exc


def _parse_review_json(raw: str) -> list[dict[str, Any]]:
  data: Any = None
  try:
    data = extract_clean_json(raw)
  except Exception:  # noqa: BLE001
    data = None
  if not isinstance(data, dict):
    try:
      data = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
      raise ValueError("Flash không trả về JSON hợp lệ") from exc
  fixes = data.get("fixes", []) if isinstance(data, dict) else None
  if not isinstance(fixes, list):
    raise ValueError("JSON thiếu trường fixes dạng list")
  if not all(isinstance(f, dict) for f in fixes):
    raise ValueError("fixes chứa phần tử không phải object")
  return fixes


def _validate_review_items(
    q: QuestionItem, items: Any
) -> tuple[Optional[list[dict[str, Any]]], str]:
  """Chặn các sửa đổi nghi bịa: trả (items sạch, '') hoặc (None, lý do)."""
  if not isinstance(items, list) or not items or len(items) > 3:
    return None, "items không hợp lệ (cần 1-3 phần tử)"
  clean: list[dict[str, Any]] = []
  for it in items:
    if not isinstance(it, dict):
      return None, "item không phải object"
    stem = _tidy(it.get("stem"))
    if not stem:
      return None, "stem rỗng"
    raw_opts = it.get("options")
    if not isinstance(raw_opts, list) or not raw_opts:
      return None, "options không hợp lệ"
    opts: list[str] = []
    for raw in raw_opts:
      m = _REVIEW_OPT_RE.match(str(raw))
      if not m:
        return None, f"lựa chọn sai định dạng: {str(raw)[:30]!r}"
      body = _tidy(m.group(2)) or EMPTY_ANSWER_TEXT
      opts.append(f"{m.group(1).upper()}. {body}")
    letters = [o[0] for o in opts]
    if len(letters) > 4 or letters != list("ABCD")[: len(letters)]:
      return None, f"thứ tự/số lượng lựa chọn sai: {''.join(letters)}"
    q_num = str(it.get("q_num") or q.q_num).strip()
    if not q_num.isdigit():
      return None, f"q_num không hợp lệ: {q_num!r}"
    clean.append({
        "q_num": q_num,
        "stem": stem,
        "options": opts,
        "student_note": _tidy(it.get("student_note")),
    })

  nums = [c["q_num"] for c in clean]
  if nums[0] != str(q.q_num):
    return None, "phần tử đầu phải giữ q_num gốc"
  if len(set(nums)) != len(nums) or (
      len(nums) > 1 and [int(n) for n in nums] != sorted(int(n) for n in nums)
  ):
    return None, "q_num của các câu tách bị trùng/sai thứ tự"

  old_text = " ".join([q.stem, *q.options, q.student_note])
  new_text = " ".join(
      " ".join([c["stem"], *c["options"], c["student_note"]]) for c in clean
  )
  old_parts = [q.stem, *q.options, q.student_note]
  new_parts = [
      part for c in clean for part in (c["stem"], *c["options"], c["student_note"])
  ]
  old_nums, old_pairs = _numeric_signature(old_parts)
  new_nums, new_pairs = _numeric_signature(new_parts)
  extra_nums, extra_pairs = new_nums - old_nums, new_pairs - old_pairs
  if extra_nums or extra_pairs:
    return None, (
        "số liệu/đơn vị mới hoặc bị đổi so với bản gốc: "
        f"{sorted(extra_nums)} {sorted(extra_pairs)}"
    )
  empty_key = _cmp_norm(EMPTY_ANSWER_TEXT)
  old_bodies = {o[0]: o[3:] for o in q.options}
  old_sources = [s for s in (q.stem, *old_bodies.values(), q.student_note) if s]
  for c in clean:
    for opt in c["options"]:
      body = opt[3:]
      if _cmp_norm(body) == empty_key:
        continue
      if len(clean) == 1:
        old = old_bodies.get(opt[0])
        if old is None:
          return None, f"thêm lựa chọn {opt[0]} không có trong bản gốc"
        if _coverage(body, old) < 0.8:
          return None, f"nội dung lựa chọn {opt[0]} bị thay đổi/đảo chỗ"
      elif max((_coverage(body, src) for src in old_sources), default=0.0) < 0.8:
        return None, f"lựa chọn {opt[0]} của câu {c['q_num']} không có trong bản gốc"
  old_n, new_n = _cmp_norm(old_text), _cmp_norm(new_text)
  if len(new_n) > len(old_n) * 1.25 + 40:
    return None, "nội dung sau sửa dài bất thường (nghi thêm thông tin)"
  ratio = difflib.SequenceMatcher(None, old_n, new_n).ratio()
  if ratio < REVIEW_MIN_SIMILARITY:
    return None, f"khác bản gốc quá nhiều (similarity={ratio:.2f})"
  return clean, ""


def _infer_key(new_opts: list[str], old_colored: list[str]) -> Optional[str]:
  for opt in new_opts:
    body = _cmp_norm(opt[3:])
    if not body or body == _cmp_norm(EMPTY_ANSWER_TEXT):
      continue
    for old in old_colored:
      if difflib.SequenceMatcher(None, body, _cmp_norm(old[3:])).ratio() >= 0.8:
        return opt[0]
  return None


def _build_reviewed(
    q: QuestionItem, clean: list[dict[str, Any]]
) -> list[QuestionItem]:
  old_colored = [q.options[i] for i in q.colored_opt_idx if i < len(q.options)]
  result: list[QuestionItem] = []
  for k, it in enumerate(clean):
    if len(clean) == 1:
      key = q.raw_key if q.raw_key in [o[0] for o in it["options"]] else None
      keep_image = q.has_image
    else:
      key = _infer_key(it["options"], old_colored)
      keep_image = q.has_image and bool(IMAGE_HINT_RE.search(it["stem"]))
    result.append(replace(
        q,
        id=q.id if k == 0 else f"{q.id}_s{k + 1}",
        q_num=it["q_num"],
        stem=it["stem"],
        options=it["options"],
        student_note=_merge_notes(q.student_note if k == 0 else "", it["student_note"]),
        raw_key=key,
        has_image=keep_image,
        image_path=q.image_path if keep_image else None,
        colored_fragments=[],
        colored_opt_idx=[],
        reviewed=True,
    ))
  return result


def _snap(q: QuestionItem) -> dict[str, Any]:
  return {"q_num": q.q_num, "stem": q.stem, "options": list(q.options),
          "student_note": q.student_note, "raw_key": q.raw_key}


def _review_cache_paths(
    pdf_path: str | Path, source_hash: Optional[str] = None
) -> tuple[Path, Path]:
  source = Path(pdf_path)
  file_key = common.make_file_key(source)
  if source_hash is None:
    source_hash = common.file_sha256(source)
  review_dir = (
      Path(common.EXAM_CACHE_DIR) / file_key / source_hash / "review"
  )
  return (
      review_dir / f"{file_key}_review.json",
      review_dir / f"{file_key}_review_log.md",
  )


def _pdf_digest(pdf_path: str | Path) -> str:
  try:
    return common.file_sha256(pdf_path)
  except OSError:
    return ""


def _review_fingerprint(
    questions: list[QuestionItem],
    model: str,
    pdf_path: str | Path = "",
    fallback_model: str = "",
    pdf_hash: Optional[str] = None,
) -> str:
  content_questions = []
  for question in questions:
    content = asdict(question)
    content.pop("image_path", None)
    content_questions.append(content)
  blob = json.dumps(
      {
          "v": REVIEW_PROMPT_VERSION,
          "model": model,
          "fallback_model": fallback_model or _review_fallback_model(),
          "pdf": pdf_hash if pdf_hash is not None else _pdf_digest(pdf_path),
          "q": content_questions,
      },
      ensure_ascii=False, sort_keys=True,
  )
  return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _load_review_cache(
    cache_path: Path,
    source_hash: str,
    fingerprint: str,
    chunk_count: int,
    force: bool,
) -> tuple[Optional[list[QuestionItem]], dict[int, list[QuestionItem]], str]:
  if force:
    return None, {}, "bỏ qua cache do yêu cầu --force"
  if not cache_path.is_file():
    return None, {}, "không có file cache"
  try:
    cached = json.loads(cache_path.read_text(encoding="utf-8"))
  except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
    return None, {}, f"không đọc/parse được cache: {type(exc).__name__}: {exc}"
  if not isinstance(cached, dict):
    return None, {}, "schema cache không phải object JSON"
  if cached.get("source_hash") != source_hash:
    return None, {}, "source_hash khác"
  if cached.get("fingerprint") != fingerprint:
    cached_model = cached.get("model")
    if cached_model and cached_model != _review_model():
      reason = f"model khác ({cached_model} → {_review_model()})"
    else:
      reason = "fingerprint khác (model/prompt/PDF/câu đã parse thay đổi)"
    return None, {}, reason

  if "questions" in cached:
    raw_questions = cached["questions"]
    if isinstance(raw_questions, list) and raw_questions:
      try:
        restored = [QuestionItem(**item) for item in raw_questions]
      except (TypeError, ValueError) as exc:
        return None, {}, f"schema questions không hợp lệ: {type(exc).__name__}: {exc}"
      return restored, {}, ""
    return None, {}, "schema questions không phải list hoặc bị rỗng"

  raw_chunks = cached.get("chunks")
  if not isinstance(raw_chunks, dict):
    return None, {}, "cache không có questions hoặc checkpoints nhóm hợp lệ"
  chunks: dict[int, list[QuestionItem]] = {}
  invalid: list[str] = []
  for raw_index, raw_questions in raw_chunks.items():
    try:
      index = int(raw_index)
      if (
          not 1 <= index <= chunk_count
          or not isinstance(raw_questions, list)
          or not raw_questions
      ):
        raise ValueError("chỉ số nhóm ngoài phạm vi hoặc dữ liệu không phải list")
      chunks[index] = [QuestionItem(**item) for item in raw_questions]
    except (TypeError, ValueError) as exc:
      invalid.append(f"nhóm {raw_index}: {exc}")
  reason = ""
  if invalid:
    reason = "checkpoint không hợp lệ (" + "; ".join(invalid) + ")"
  elif len(chunks) != chunk_count:
    reason = f"checkpoint chưa đủ nhóm ({len(chunks)}/{chunk_count})"
  else:
    reason = "đủ checkpoint nhóm nhưng chưa có cache tổng hợp"
  return None, chunks, reason


def _save_review_cache(
    cache_path: Path,
    source_hash: str,
    fingerprint: str,
    model: str,
    chunks: dict[int, list[QuestionItem]],
    questions: Optional[list[QuestionItem]] = None,
) -> None:
  payload: dict[str, Any] = {
      "source_hash": source_hash,
      "fingerprint": fingerprint,
      "model": model,
      "prompt_version": REVIEW_PROMPT_VERSION,
      "chunks": {
          str(index): [asdict(q) for q in values]
          for index, values in sorted(chunks.items())
      },
  }
  if questions is not None:
    payload["questions"] = [asdict(q) for q in questions]

  cache_path.parent.mkdir(parents=True, exist_ok=True)
  temp_path = cache_path.with_name(f"{cache_path.name}.tmp")
  with cache_write_lock(cache_path):
    temp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temp_path, cache_path)


def _write_review_log(
    log_path: Path, pdf_path: str | Path, model: str, entries: list[dict[str, Any]]
) -> None:
  def block(title: str, d: dict[str, Any]) -> list[str]:
    opts = "\n".join(f"    - {o}" for o in d.get("options", []))
    return [
        f"  - **{title}** (câu {d.get('q_num')}, raw_key={d.get('raw_key')})",
        f"    - stem: {d.get('stem')}",
        f"    - options:\n{opts}" if opts else "    - options: (trống)",
        f"    - student_note: {d.get('student_note') or '(trống)'}",
    ]

  counts: dict[str, int] = {}
  for e in entries:
    counts[e["type"]] = counts.get(e["type"], 0) + 1
  lines = [
      f"# Gemini Flash - rà soát PDF: {Path(pdf_path).name}",
      f"- Model: `{model}` | prompt: `{REVIEW_PROMPT_VERSION}`",
      "- Tổng hợp: " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "không có thay đổi"),
      "",
  ]
  for e in entries:
    lines.append(f"## [{e['type'].upper()}] {e.get('source_id', '')}")
    if e.get("reason"):
      lines.append(f"- Lý do: {e['reason']}")
    for c in e.get("changes", []):
      lines.append(f"- Thay đổi: {c}")
    for f_ in e.get("flags", []):
      lines.append(f"- Flag: {f_}")
    if e.get("before"):
      lines.extend(block("TRƯỚC", e["before"]))
    for after in e.get("after", []):
      lines.extend(block("SAU", after))
    lines.append("")
  log_path.parent.mkdir(parents=True, exist_ok=True)
  log_path.write_text("\n".join(lines), encoding="utf-8")


def review_questions_with_ai(
    questions: list[QuestionItem],
    doc: Optional[fitz.Document],
    pdf_path: str | Path,
    force: bool = False,
    source_hash: Optional[str] = None,
) -> list[QuestionItem]:
  """Gửi kết quả parse lên Gemini Flash để rà soát/sửa lỗi; luôn ghi log.

  Không bao giờ làm hỏng pipeline: lỗi bất kỳ -> giữ nguyên bản parse gốc.
  """
  try:
    return _review_questions_impl(
        questions, doc, pdf_path, force, source_hash
    )
  except Exception as exc:  # noqa: BLE001
    print(f"[Gemini Flash - Rà soát PDF] ⚠ Bỏ qua do lỗi: {exc}", flush=True)
    return questions


def _review_questions_impl(
    questions: list[QuestionItem],
    doc: Optional[fitz.Document],
    pdf_path: str | Path,
    force: bool,
    source_hash: Optional[str] = None,
) -> list[QuestionItem]:
  model = _review_model()
  fallback_model = _review_fallback_model()
  log_tag = f"[Gemini Flash - Rà soát PDF: {Path(pdf_path).name}]"
  if source_hash is None:
    source_hash = _pdf_digest(pdf_path)
  cache_path, log_path = _review_cache_paths(pdf_path, source_hash)
  checkpoint_path = (
      cache_path.with_name(f"{cache_path.stem}.partial{cache_path.suffix}")
      if force else cache_path
  )
  fingerprint = _review_fingerprint(
      questions, model, pdf_path, fallback_model, source_hash
  )
  chunks = _review_chunks(questions)
  cached_questions, cached_chunks, miss_reason = _load_review_cache(
      cache_path, source_hash, fingerprint, len(chunks), force
  )
  if cached_questions is not None:
    log_cache_event(
        f"{log_tag} HIT | key={fingerprint} | file={cache_path} | "
        f"{len(cached_questions)} câu"
    )
    return cached_questions

  log_cache_event(
      f"{log_tag} MISS | key={fingerprint} | file={cache_path} | "
      f"lý do: {miss_reason}"
  )
  if cached_chunks:
    log_cache_event(
        f"{log_tag} checkpoint nhóm: {len(cached_chunks)}/{len(chunks)}; "
        f"sẽ khôi phục nhóm đã lưu và chỉ gọi lại nhóm còn thiếu."
    )

  keys = _review_keys()
  if not keys:
    missing_chunks = [
        index for index in range(1, len(chunks) + 1)
        if index not in cached_chunks
    ]
    result: list[QuestionItem] = []
    for index, chunk in enumerate(chunks, start=1):
      result.extend(cached_chunks.get(index, chunk))
    if missing_chunks:
      print(
          "[Gemini Flash - Rà soát PDF] Bỏ qua các nhóm cần gọi "
          f"{', '.join(map(str, missing_chunks))}: chưa cấu hình "
          "GEMINI_API_KEY(S); khôi phục checkpoint có sẵn.",
          flush=True,
      )
    elif result:
      log_cache_event(
          f"{log_tag} khôi phục đủ {len(chunks)} checkpoint nhóm khi không "
          "có API key."
      )
      try:
        _save_review_cache(
            cache_path, source_hash, fingerprint, model, cached_chunks, result
        )
      except (OSError, TypeError, ValueError) as exc:
        log_cache_event(
            f"{log_tag} lỗi lưu cache hoàn chỉnh | key={fingerprint} | "
            f"file={cache_path} | {type(exc).__name__}: {exc}"
        )
    return result

  nums: list[Optional[int]] = [
      int(q.q_num) if str(q.q_num).isdigit() else None for q in questions
  ]
  anomalies = {
      q.id: _detect_anomalies(
          q, nums[i - 1] if i > 0 else None,
          nums[i + 1] if i + 1 < len(nums) else None,
      )
      for i, q in enumerate(questions)
  }

  print(
      f"{log_tag} {len(questions)} câu / {len(chunks)} nhóm → {model} "
      f"(dự phòng: {fallback_model})",
      flush=True,
  )
  entries: list[dict[str, Any]] = []
  result: list[QuestionItem] = []
  had_error = False

  for ci, chunk in enumerate(chunks, start=1):
    if ci in cached_chunks:
      result.extend(cached_chunks[ci])
      log_cache_event(
          f"{log_tag} nhóm {ci}/{len(chunks)} HIT | key={fingerprint} | "
          f"file={cache_path}"
      )
      continue

    ids = {q.id for q in chunk}
    chunk_result: list[QuestionItem] = []
    pages = sorted({q.page_idx for q in chunk})
    if len(chunk[-1].options) < 4:
      pages = sorted({*pages, chunk[-1].page_idx + 1})
    payload = [{
        "source_id": q.id, "q_num": q.q_num, "stem": q.stem,
        "options": q.options, "student_note": q.student_note,
        "colored_fragments": q.colored_fragments, "anomalies": anomalies[q.id],
    } for q in chunk]
    user_text = "Hiệu đính các câu sau:\n" + json.dumps(
        {"questions": payload}, ensure_ascii=False
    )
    try:
      raw = _call_review_model(
          REVIEW_SYSTEM_PROMPT,
          user_text,
          _render_pages(doc, pages),
          model,
          keys,
          fallback_model,
      )
      fixes = _parse_review_json(raw)
    except Exception as exc:  # noqa: BLE001
      had_error = True
      entries.append({"type": "error", "source_id": f"nhóm {ci}",
                      "reason": str(exc)})
      print(f"  ⚠ {log_tag} {ci}/{len(chunks)} lỗi: {exc}", flush=True)
      result.extend(chunk)
      log_cache_event(
          f"{log_tag} nhóm {ci}/{len(chunks)} MISS | key={fingerprint} | "
          f"file={cache_path} | lý do: lỗi gọi/parse Gemini: {exc}"
      )
      continue

    by_id: dict[str, dict[str, Any]] = {}
    for fix in fixes:
      sid = str(fix.get("source_id", ""))
      if sid in ids and sid not in by_id:
        by_id[sid] = fix
      else:
        entries.append({"type": "rejected", "source_id": sid,
                        "reason": "source_id không thuộc nhóm hoặc bị trùng"})

    for q in chunk:
      fix = by_id.get(q.id)
      if fix is None:
        chunk_result.append(q)
        continue
      changes = [str(c) for c in fix.get("changes", []) if c] if isinstance(fix.get("changes"), list) else []
      flags = [str(f) for f in fix.get("flags", []) if f] if isinstance(fix.get("flags"), list) else []
      if fix.get("items") is None:
        entries.append({"type": "flag", "source_id": q.id, "flags": flags,
                        "changes": changes, "before": _snap(q)})
        chunk_result.append(q)
        continue
      clean, reason = _validate_review_items(q, fix.get("items"))
      if clean is None:
        entries.append({"type": "rejected", "source_id": q.id, "reason": reason,
                        "changes": changes, "flags": flags, "before": _snap(q)})
        chunk_result.append(q)
        continue
      new_items = _build_reviewed(q, clean)
      entries.append({
          "type": "split" if len(new_items) > 1 else "fixed",
          "source_id": q.id, "changes": changes, "flags": flags,
          "before": _snap(q), "after": [_snap(x) for x in new_items],
      })
      chunk_result.extend(new_items)
    result.extend(chunk_result)
    cached_chunks[ci] = chunk_result
    try:
      _save_review_cache(
            checkpoint_path, source_hash, fingerprint, model, cached_chunks
      )
      log_cache_event(
          f"{log_tag} đã lưu checkpoint nhóm {ci}/{len(chunks)} | "
            f"key={fingerprint} | file={checkpoint_path}"
      )
    except (OSError, TypeError, ValueError) as exc:
      log_cache_event(
          f"{log_tag} lỗi lưu checkpoint nhóm {ci}/{len(chunks)} | "
          f"key={fingerprint} | file={checkpoint_path} | "
          f"{type(exc).__name__}: {exc}"
      )
    print(f"  ✓ {log_tag} {ci}/{len(chunks)} xong", flush=True)

  try:
    _write_review_log(log_path, pdf_path, model, entries)
  except OSError as exc:
    log_cache_event(
        f"{log_tag} lỗi ghi log rà soát | file={log_path} | "
        f"{type(exc).__name__}: {exc}"
    )
  if not had_error:
    try:
      _save_review_cache(
          checkpoint_path, source_hash, fingerprint, model, cached_chunks,
          result
      )
      if force:
        with cache_write_lock(cache_path):
          os.replace(checkpoint_path, cache_path)
      log_cache_event(
          f"{log_tag} đã lưu cache hoàn chỉnh | key={fingerprint} | "
          f"file={cache_path}"
      )
    except (OSError, TypeError, ValueError) as exc:
      log_cache_event(
          f"{log_tag} lỗi lưu cache hoàn chỉnh | key={fingerprint} | "
          f"file={cache_path} | {type(exc).__name__}: {exc}"
      )
  elif force:
    log_cache_event(
          f"{log_tag} lần --force có nhóm lỗi; giữ nguyên file cache chính cũ, "
          f"không thay thế | file={cache_path} | "
          f"checkpoint chưa hoàn chỉnh={checkpoint_path}"
    )
  summary: dict[str, int] = {}
  for e in entries:
    summary[e["type"]] = summary.get(e["type"], 0) + 1
  print(
      f"{log_tag} {len(questions)} → {len(result)} câu | "
      + (", ".join(f"{k}={v}" for k, v in sorted(summary.items())) or "không có thay đổi")
      + f" | Log: {log_path}",
      flush=True,
  )
  return result


def preprocess_pdf(
    pdf_path: str | Path,
    img_out_dir: str | Path = DEFAULT_IMG_DIR,
    ai_review: Optional[bool] = None,
    review_force: bool = False,
) -> list[QuestionItem]:
  """Hàm chính đọc file PDF đề thi, trích xuất câu hỏi và xuất ảnh trang nếu có.

  ai_review: None = theo env EXAM_PREPROCESS_AI_REVIEW (mặc định bật);
  True/False = ép bật/tắt. review_force=True bỏ qua cache review.
  """
  try:
    with open_pdf(pdf_path) as doc:
      lines = _extract_clean_lines(doc)
      questions = parse_questions(lines, doc=doc, img_out_dir=img_out_dir)
      source_hash = None
      if questions and _review_enabled(ai_review):
        source_hash = _pdf_digest(pdf_path)
        questions = review_questions_with_ai(
            questions,
            doc,
            pdf_path,
            force=review_force,
            source_hash=source_hash,
        )
      dup_entries = mark_duplicate_options(questions)
      if dup_entries:
        if source_hash is None:
          source_hash = _pdf_digest(pdf_path)
        _, review_log = _review_cache_paths(pdf_path, source_hash)
        dup_log = review_log.with_name(
            review_log.name.replace("_review_log", "_duplicates_log")
        )
        _write_review_log(dup_log, pdf_path, "rule-based", dup_entries)
        print(
            f"[Trùng đáp án] {len(dup_entries)} câu có lựa chọn trùng → "
            f"'{DUPLICATE_ANSWER_TEXT} với <chữ cái>'. Log: {dup_log}",
            flush=True,
        )
      return questions
  except PDFError as exc:
    print(f"[PDF] {Path(pdf_path).name}: {exc}", flush=True)
    return []


def configure_formula_mode(questions: list[QuestionItem]) -> str:
  total = len(questions)
  calc_count = sum(1 for q in questions if MATH_INTENT_RE.search(q.stem))
  ratio = (calc_count / total * 100) if total else 0.0
  default_choice = "1" if calc_count > 0 else "3"

  print(
      f"[Pre-Router] Phát hiện {calc_count}/{total} câu ({ratio:.1f}%) có phép"
      " tính."
  )
  matches = [q for q in questions if MATH_INTENT_RE.search(q.stem)]
  for q in matches[:15]:
    snippet = re.sub(r"\s+", " ", q.stem).strip()
    if len(snippet) > 70:
      snippet = snippet[:70].rstrip() + "..."
    print(f"  - Câu {q.q_num or q.id}: {snippet}")
  if len(matches) > 15:
    print(f"  ... và {len(matches) - 15} câu khác")

  prompt = (
      "Chế độ formula_work:\n"
      "  [1] Chỉ câu tính toán (mặc định nếu phát hiện phép tính)\n"
      "  [2] Toàn bộ câu hỏi (kể cả câu lý thuyết và phép tính)\n"
      "  [3] Chỉ câu lý thuyết (không tạo công thức tính; Tắt formula_work)\n"
      f"  (Enter={default_choice}): "
  )
  log_prompt(prompt)
  try:
    choice = input().strip() or default_choice
  except EOFError:
    if current_logger() is not None:
      current_logger().write("\n", update_status=False)
      terminal_prompt("\n")
    print()
    print(
        "Không có dữ liệu tương tác; dùng mặc định "
        f"{default_choice}."
    )
    choice = default_choice
  else:
    logger = current_logger()
    if logger is not None:
      logger.write("\n", update_status=False)
  return {"1": "calc_only", "2": "all", "3": "off"}.get(choice, "calc_only")


def slugify_vi(text: str) -> str:
  """Chuẩn hóa tiếng Việt thành slug ASCII ổn định."""
  return _slugify_vi(text)


def detect_subject_slug(pdf_path: str | Path) -> str:
  """Ưu tiên tên file và tiêu đề môn học thực sự để đề xuất subject slug."""
  aliases = {
      "tiêu hóa": "tieu-hoa",
      "dinh dưỡng": "dinh-duong",
      "da liễu": "da-lieu",
      "nội tiết": "noi-tiet",
      "miễn dịch": "mien-dich",
      "ngoại khoa": "ngoai-khoa",
      "sản khoa": "san-khoa",
  }
  watermark_re = re.compile(
      r"(?:biên\s+soạn\s+bởi|cấm\s+chia\s+sẻ|clb|câu\s+lạc\s+bộ|"
      r"lưu\s+hành\s+nội\s+bộ|tủ\s+sách\s+khoa\s+y|copyright|"
      r"from\s*:|bản\s+quyền|all\s+rights)",
      re.IGNORECASE,
  )

  path = Path(pdf_path)
  try:
    with open_pdf(path) as doc:
      if not doc:
        doc_text = ""
      else:
        doc_text = doc[0].get_text("text")
  except (PDFError, Exception):
    doc_text = ""

  for line in doc_text.splitlines():
    title = re.sub(r"\s+", " ", line).strip()
    if len(title) < 3 or watermark_re.search(title):
      continue
    low = title.lower()
    for name, slug in aliases.items():
      if name in low or slugify_vi(name) in slugify_vi(title):
        return slug
    if re.search(r"\b(?:đề|thi|kiểm tra|bài thi)\b", low, re.IGNORECASE):
      continue
    slug = slugify_vi(title)
    if slug and not re.search(r"\b(?:câu|trắc nghiệm|multiple choice)\b", low, re.IGNORECASE):
      return slug

  filename_text = re.sub(
      r"\b(?:ocr|pdf|ans|answer|de|đề|thi|y\d{2,4})\b",
      " ",
      path.stem,
      flags=re.IGNORECASE,
  )
  filename_low = filename_text.lower()
  for name, slug in aliases.items():
    if name in filename_low:
      return slug
  generic_filename_re = re.compile(
      r"(?:^|[-_\s])(docmint|interactive|test|đề thi|đề kiểm tra)(?:$|[-_\s])",
      re.IGNORECASE,
  )
  if (
      filename_text.strip()
      and not watermark_re.search(filename_text)
      and not generic_filename_re.search(filename_text)
  ):
    filename_slug = slugify_vi(filename_text)
    if filename_slug:
      return filename_slug
  return "tong-hop"


def detect_subject_label(pdf_path: str | Path, detected_slug: str = "") -> str:
  """Lấy nhãn môn học trực tiếp từ tiêu đề/tên file, không title-case slug."""
  aliases = {
      "tiêu hóa": "Tiêu Hóa",
      "dinh dưỡng": "Dinh Dưỡng",
      "da liễu": "Da Liễu",
      "nội tiết": "Nội Tiết",
      "miễn dịch": "Miễn Dịch",
      "ngoại khoa": "Ngoại Khoa",
      "sản khoa": "Sản Khoa",
  }
  text_candidates: list[str] = []
  try:
    with open_pdf(pdf_path) as doc:
      if doc:
        text_candidates.extend(doc[0].get_text("text").splitlines())
  except (PDFError, Exception):
    pass
  text_candidates.append(Path(pdf_path).stem)
  for candidate in text_candidates:
    candidate = unicodedata.normalize("NFC", re.sub(r"\s+", " ", candidate).strip())
    low = candidate.lower()
    for name, label in aliases.items():
      if name in low or _slugify_vi(name) == _slugify_vi(candidate):
        return label
  if detected_slug:
    for name, _ in aliases.items():
      if _slugify_vi(name) == detected_slug:
        return unicodedata.normalize("NFC", name.title())
  if text_candidates:
    label = unicodedata.normalize("NFC", text_candidates[0])
    if len(label) >= 3 and not re.search(r"\b(?:đề|thi|kiểm tra)\b", label, re.I):
      return label
  return unicodedata.normalize("NFC", str(detected_slug or "Tổng Hợp"))


def route_and_batch(
    questions: list[QuestionItem], formula_mode: str
) -> list[dict]:
  buckets: dict[str, list[QuestionItem]] = {
      "image": [],
      "long_clinical": [],
      "short": [],
  }

  for q in questions:
    if q.has_image:
      q.bucket = "image"
      q.hint_group = None
    elif len(q.stem.split()) >= 30 or CLINICAL_RE.search(q.stem):
      q.bucket = "long_clinical"
      q.hint_group = 7
    else:
      q.bucket = "short"
    buckets[q.bucket].append(q)

  batch_sizes = {
      "image": 1,
      "long_clinical": 3,
      "short": 15,
  }
  batches = []

  for b_name, items in buckets.items():
    size = batch_sizes[b_name]
    for i in range(0, len(items), size):
      chunk = items[i : i + size]
      use_formula = (formula_mode == "all") or (
          formula_mode == "calc_only"
          and any(MATH_INTENT_RE.search(x.stem) for x in chunk)
      )
      payload_items = [
          {
              "id": x.id,
              "stem": x.stem,
              "options": x.options,
              "hint_group": x.hint_group,
              "image_path": x.image_path,
          }
          for x in chunk
      ]
      batches.append({
          "bucket": b_name,
          "require_formula_work": use_formula,
          "questions": payload_items,
          "audit_meta": {
              x.id: {"raw_key": x.raw_key, "student_note": x.student_note}
              for x in chunk
          },
      })
  return batches


def parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser(
      description="Tiền xử lý PDF đề thi y khoa trước khi chạy pipeline 5 bước."
  )
  parser.add_argument(
      "--in",
      dest="input_path",
      nargs="*",
      default=None,
  )
  parser.add_argument(
      "--img-out",
      type=Path,
      default=common.EXAM_IMG_DIR,
  )
  parser.add_argument(
      "--no-ai-review",
      action="store_true",
      help="Tắt bước rà soát trích xuất sau khi parse.",
  )
  parser.add_argument(
      "--force-review",
      action="store_true",
      help="Bỏ qua cache rà soát trích xuất và gọi lại.",
  )
  return parser.parse_args()


def _load_dotenv_best_effort() -> None:
  try:
    from dotenv import load_dotenv
  except ImportError:
    return
  env_path = Path(common.REPO_ROOT) / ".env"
  if env_path.is_file():
    load_dotenv(env_path, override=False)


def _can_prompt_for_input() -> bool:
  return bool(
      getattr(sys.stdin, "isatty", lambda: False)()
      and getattr(sys.stdout, "isatty", lambda: False)()
      and not os.getenv("CI")
  )


def _validate_preprocessor_inputs(paths: list[Path]) -> list[Path]:
  from src.core import ui

  valid_paths: list[Path] = []
  use_spinner = _can_prompt_for_input() and len(paths) <= 3
  for path in paths:
    if use_spinner:
      with ui.path_status(f"Đang kiểm tra {path}"):
        time.sleep(0.15)
        valid, rejected = common.validate_paths([path], kind="any", exts=(".pdf",))
    else:
      valid, rejected = common.validate_paths([path], kind="any", exts=(".pdf",))
    if valid:
      ui.path_result(valid[0], valid=True)
      valid_paths.append(valid[0])
    else:
      path_text, reason = rejected[0] if rejected else (str(path), "Đường dẫn không hợp lệ")
      ui.path_result(
          path_text,
          valid=False,
          detail="File not founded" if reason == "Đường dẫn không tồn tại" else reason,
      )
  return valid_paths


def _resolve_preprocessor_inputs(cli_values) -> list[Path]:
  defaults, _ = common.resolve_inputs("giai_de_input", common.DE_THI_DIR, None)
  prompted_selection = False
  if cli_values is None and _can_prompt_for_input():
    selected = common.prompt_dropped_paths(
        "Chọn file hoặc thư mục PDF đề thi:",
        "any",
        (".pdf",),
        True,
        " | ".join(map(str, defaults)),
    )
    if selected is None:
      paths = defaults
    elif not selected:
      print("Không có đường dẫn hợp lệ được chọn; dừng trước khi xử lý.")
      raise SystemExit(1)
    else:
      paths = selected
      prompted_selection = True
  else:
    paths, _ = common.resolve_inputs("giai_de_input", common.DE_THI_DIR, cli_values)

  if not paths:
    print("Không có đường dẫn input được cấu hình cho đề thi.")
    print(f"Hãy chọn thư mục hoặc thêm giai_de_input trong config/dir.txt (mặc định: {common.DE_THI_DIR.resolve()}).")
    raise SystemExit(1)
  validated = paths if prompted_selection else _validate_preprocessor_inputs(paths)
  if not validated:
    print("Không có đường dẫn input hợp lệ; dừng trước khi xử lý.")
    print(f"Hãy kiểm tra đường dẫn trong config/dir.txt hoặc chọn lại; mặc định: {common.DE_THI_DIR.resolve()}.")
    raise SystemExit(1)
  return validated


def main() -> None:
  _load_dotenv_best_effort()
  args = parse_args()
  input_paths = _resolve_preprocessor_inputs(args.input_path)
  pdfs: list[Path] = []
  folders_with_files = False
  for input_path in input_paths:
    if input_path.is_file():
      candidates = [input_path]
    else:
      files = sorted(
          (path for path in input_path.rglob("*") if path.is_file()),
          key=lambda path: str(path).casefold(),
      )
      if not files:
        print(f"Thư mục rỗng: {input_path}")
      else:
        folders_with_files = True
        print(f"Các file tìm thấy trong thư mục {input_path}:")
        for path in files:
          print(f"  - {path}")
        if not any(path.suffix.lower() == ".pdf" for path in files):
          print(f"Thư mục có file nhưng không có PDF được hỗ trợ: {input_path}")
      candidates = [path for path in files if path.suffix.lower() == ".pdf"]
    pdfs.extend(candidates)
  pdfs = sorted(set(pdfs), key=lambda path: str(path).casefold())
  if not pdfs:
    if folders_with_files:
      print(f"Có file trong thư mục đã chọn nhưng không tìm thấy PDF: {' | '.join(map(str, input_paths))}")
    else:
      print(f"Không tìm thấy file PDF trong: {' | '.join(map(str, input_paths))}")
    print(f"Hãy đặt file đề thi .pdf vào thư mục đã chọn; mặc định: {common.DE_THI_DIR.resolve()}.")
    legacy_dir = common.REPO_ROOT / "de_thi"
    if legacy_dir.is_dir():
      print(f"Phát hiện thư mục đề thi cũ còn sót: {legacy_dir.resolve()}")
      print("Hãy di chuyển đề thi sang workspace/de_thi/ sau refactor.")
    raise SystemExit(1)
  for pdf_path in pdfs:
    questions = preprocess_pdf(
        pdf_path,
        args.img_out,
        ai_review=False if args.no_ai_review else None,
        review_force=args.force_review,
    )
    print(f"{pdf_path}: {len(questions)} câu")


if __name__ == "__main__":
  main()
