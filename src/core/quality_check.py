"""
Kiểm tra chất lượng OFFLINE (không dùng AI) cho các trang Markdown do process_book.py tạo ra.

1) Bất thường cấu trúc: trang quá ngắn, lặp dòng liên tiếp >= 3 lần, nhiều thẻ [không rõ].
2) Chính tả song ngữ Anh - Việt:
   - Tiếng Việt: kiểm tra từng âm tiết theo quy tắc ngữ âm (phụ âm đầu + vần + dấu thanh), không cần từ điển.
     Bắt tốt lỗi mất dấu / sai dấu / dính ký tự rác do OCR (ví dụ "hoc" thay cho "học", "tiêt" thay cho "tiết").
   - Tiếng Anh: từ điển của pyspellchecker (nếu có cài).
   - Thuật ngữ y khoa: file medical_terms.txt (mỗi dòng một từ, # là ghi chú) để không báo nhầm.
Chỉ trả kết quả để in ra log; không tự sửa file và không gọi API.
"""
from __future__ import annotations

import hashlib
import json
import re
import statistics
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal

SENTINEL = "<<TRANG_TRONG>>"
QC_VERSION = 2

WATERMARK_RE = re.compile(
    r"\s*BIÊN\s+SOẠN\s+BỞI\s+.*?NGHIÊM\s+CẤM\s+CHIA\s+SẺ[^\n]*",
    re.IGNORECASE,
)
ADJACENT_REPEAT_RE = re.compile(
    r"\b([^\W\d_]+)\s+\1\b",
    re.IGNORECASE | re.UNICODE,
)
OCR_CORRECTIONS = (
    (re.compile(r"suy\s+thượng\s+thân\s+mạn", re.I), "suy thượng thận mạn"),
    (re.compile(r"Được\s+bác\s+chẩn\s+đoán", re.I), "Được bác sĩ chẩn đoán"),
    (re.compile(r"nồng\s+cortisol", re.I), "nồng độ cortisol"),
    (re.compile(r"chẩn\s+đoán\s+đoán", re.I), "chẩn đoán"),
    (re.compile(r"nào\s+nào\s+sao\s+đây", re.I), "nào sau đây"),
    (re.compile(r"\bthân\s+brain\b", re.I), "thân não"),
)


def normalize_nfc(obj: Any) -> Any:
    """Chuẩn hóa đệ quy mọi chuỗi sang Unicode NFC."""
    if isinstance(obj, str):
        return unicodedata.normalize("NFC", obj)
    if isinstance(obj, list):
        return [normalize_nfc(item) for item in obj]
    if isinstance(obj, tuple):
        return tuple(normalize_nfc(item) for item in obj)
    if isinstance(obj, dict):
        return {normalize_nfc(key): normalize_nfc(value) for key, value in obj.items()}
    return obj


def clean_exam_strings(obj: Any) -> Any:
    """Chuẩn hóa NFC và lọc hậu xử lý trên mọi chuỗi trong object JSON."""
    obj = normalize_nfc(obj)
    if isinstance(obj, str):
        return clean_exam_text(obj)
    if isinstance(obj, list):
        return [clean_exam_strings(item) for item in obj]
    if isinstance(obj, tuple):
        return tuple(clean_exam_strings(item) for item in obj)
    if isinstance(obj, dict):
        return {
            clean_exam_strings(key): clean_exam_strings(value)
            for key, value in obj.items()
        }
    return obj


def slugify_vi(
    text: str,
    *,
    fallback: str = "",
    max_length: int | None = 60,
    normalization: Literal["NFD", "NFKD"] = "NFD",
    remove_combining_marks: bool = False,
) -> str:
    normalized = unicodedata.normalize("NFC", str(text or ""))
    normalized = normalized.replace("đ", "d").replace("Đ", "D")
    normalized = unicodedata.normalize(normalization, normalized)
    if remove_combining_marks:
        normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    else:
        normalized = "".join(
            ch for ch in normalized
            if unicodedata.category(ch) != "Mn"
        )
    normalized = re.sub(r"[^A-Za-z0-9]+", "-", normalized.lower())
    slug = re.sub(r"-+", "-", normalized).strip("-")
    if not slug:
        return fallback
    return slug if max_length is None else slug[:max_length]


def clean_exam_text(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    text = unicodedata.normalize("NFC", text)
    text = WATERMARK_RE.sub(" ", text)
    for pattern, replacement in OCR_CORRECTIONS:
        text = pattern.sub(replacement, text)
    # Xóa chỉ các từ lặp liền kề; các cặp láy phổ biến vẫn được giữ.
    text = ADJACENT_REPEAT_RE.sub(r"\1", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def contains_watermark(text: Any) -> bool:
    return isinstance(text, str) and bool(WATERMARK_RE.search(text))


def validate_exam_data(exam_data: dict[str, Any]) -> list[str]:
    """Cổng kiểm tra trước khi ghi/ex gộp JSON; trả danh sách vấn đề."""
    warnings: list[str] = []

    subject = str(exam_data.get("subject") or "")
    subject_label = str(exam_data.get("subject_label") or "")
    if subject and unicodedata.normalize("NFC", subject) != subject:
        warnings.append("subject chứa chuỗi không chuẩn NFC")
    if subject and (
        "--" in subject
        or any(unicodedata.category(ch) == "Mn" for ch in subject)
    ):
        warnings.append("subject chứa dấu gạch kép hoặc ký tự NFD")
    if subject_label == subject.replace("-", " ").title():
        warnings.append("subject_label có dấu hiệu bị suy ngược/bị title-case từ subject")

    def walk(value: Any, path: str) -> None:
        if isinstance(value, str):
            if unicodedata.normalize("NFC", value) != value:
                warnings.append(f"{path}: chuỗi chưa chuẩn NFC")
            if contains_watermark(value):
                warnings.append(f"{path}: còn chứa watermark")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")
        elif isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{path}.{key}")

    walk(exam_data, "$")
    for index, question in enumerate(exam_data.get("questions", []) or [], start=1):
        if not isinstance(question, dict):
            warnings.append(f"Câu Q{index}: dữ liệu câu hỏi không phải object")
            continue
        qid = str(question.get("id") or f"Q{index}")
        options = question.get("options")
        if not isinstance(options, list) or len(options) != 4:
            warnings.append(f"{qid}: không đủ 4 phương án")
            continue
        option_by_key: dict[str, str] = {}
        normalized_texts: set[str] = set()
        for option in options:
            if not isinstance(option, dict):
                warnings.append(f"{qid}: phương án không đúng cấu trúc")
                continue
            key = str(option.get("key") or "").strip().upper()
            text = clean_exam_text(option.get("text"))
            if key:
                option_by_key[key] = text
            normalized = re.sub(r"\s+", " ", text).strip().lower()
            if normalized:
                if normalized in normalized_texts:
                    warnings.append(f"{qid}: có phương án trùng nội dung")
                normalized_texts.add(normalized)
            if len(normalized) < 3:
                warnings.append(f"{qid}: phương án {key or '?'} quá ngắn/cụt")
        if set(option_by_key) != {"A", "B", "C", "D"}:
            warnings.append(f"{qid}: thiếu/không đủ khóa phương án A-D")
        note = str(question.get("student_note") or "")
        if note:
            note_norm = re.sub(r"\s+", " ", note).strip().lower()
            for text in normalized_texts:
                if len(text) >= 8 and text in note_norm:
                    warnings.append(f"{qid}: student_note có dấu hiệu chứa nội dung đáp án")

    for warning in warnings:
        print(f"[VALIDATION] ⚠ {warning}", flush=True)
    return warnings

try:  # tuỳ chọn: thiếu thì bỏ qua phần tiếng Anh
    from spellchecker import SpellChecker  # type: ignore
except Exception:  # noqa: BLE001
    SpellChecker = None  # type: ignore

# ---------------------------------------------------------------------------
# Âm tiết tiếng Việt
# ---------------------------------------------------------------------------
_TONES = {"\u0300": "huyen", "\u0309": "hoi", "\u0303": "nga", "\u0301": "sac", "\u0323": "nang"}
_ONSETS = ["ngh", "gh", "gi", "ng", "nh", "ph", "th", "tr", "ch", "kh", "qu",
           "b", "c", "d", "đ", "g", "h", "k", "l", "m", "n", "p", "r", "s", "t", "v", "x"]
_CODAS = ["ng", "nh", "ch", "c", "m", "n", "p", "t"]
_NUCLEI = {
    "iêu", "yêu", "uyê", "uôi", "ươi", "ươu", "oai", "oay", "oeo", "uây", "uya", "uyu",
    "ai", "ao", "au", "ay", "âu", "ây", "eo", "êu", "ia", "iê", "yê", "iu", "oa", "oă", "oe", "oi",
    "ôi", "ơi", "ua", "uâ", "uê", "ui", "uô", "uơ", "uy", "ưa", "ưi", "ươ", "ưu",
    "a", "ă", "â", "e", "ê", "i", "y", "o", "ô", "ơ", "u", "ư",
}
_CH_NH_OK = {"a", "ê", "i", "y", "oa", "uê", "uy"}
_NO_C_NG = {"i", "ê", "y", "ơ"}  # "ic", "êc", "yc", "ơc", "ing", "êng", "yng", "ơng" không tồn tại
_OPEN_ONLY = {"ia", "ua", "ưa", "uơ"}      # chỉ đứng cuối âm tiết (kia, mua, mưa, thuở)
_NEED_CODA = {"iê", "yê", "uô", "ươ", "uyê"}  # luôn có phụ âm cuối (tiên, uống, ương)


def _split_tone(word: str):
    nfd = unicodedata.normalize("NFD", word)
    tones = [c for c in nfd if c in _TONES]
    if len(tones) > 1:
        return None, ""
    base = unicodedata.normalize("NFC", "".join(c for c in nfd if c not in _TONES))
    return base, (_TONES[tones[0]] if tones else "")


def _vn_ok(base: str, tone: str) -> bool:
    if not base or not base.isalpha():
        return False
    for onset in [""] + [o for o in _ONSETS if base.startswith(o)]:
        rest = base[len(onset):]
        for coda in [""] + [c for c in _CODAS if rest.endswith(c)]:
            nucleus = rest[: len(rest) - len(coda)] if coda else rest
            if nucleus not in _NUCLEI:
                continue
            if coda and nucleus in _OPEN_ONLY:
                continue
            if not coda and nucleus in _NEED_CODA:
                continue
            if coda in ("c", "ch", "p", "t") and tone not in ("sac", "nang"):
                continue
            if coda in ("ch", "nh") and nucleus not in _CH_NH_OK:
                continue
            if coda in ("c", "ng") and nucleus in _NO_C_NG:
                continue
            if onset in ("ngh", "gh") and not nucleus.startswith(("e", "ê", "i", "y")):
                continue
            return True
    return False


def is_vn_syllable(word: str) -> bool:
    """Từ có phải một âm tiết tiếng Việt hợp lệ (không xét vị trí đặt dấu, chấp nhận cả hóa/hoá)."""
    base, tone = _split_tone(word.lower())
    return base is not None and _vn_ok(base, tone)


def vn_missing_tone(word: str) -> bool:
    """Từ không hợp lệ nhưng sẽ hợp lệ nếu thêm dấu sắc: nhiều khả năng OCR làm mất dấu (hoc -> học)."""
    base, tone = _split_tone(word.lower())
    return base is not None and tone in ("", "huyen", "hoi", "nga") and _vn_ok(base, "sac")


# ---------------------------------------------------------------------------
# Từ vựng y khoa người dùng
# ---------------------------------------------------------------------------
def load_vocab(path: Path | str | None) -> set[str]:
    vocab: set[str] = set()
    if not path:
        return vocab
    p = Path(path)
    try:
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                for part in re.split(r"[\s,;]+", line):
                    if part:
                        vocab.add(unicodedata.normalize("NFC", part).lower())
    except OSError:
        pass
    return vocab


# Đuôi thuật ngữ y khoa Anh/Latinh hay gặp: coi là hợp lệ để giảm báo nhầm
_MED_SUFFIX = ("itis", "osis", "emia", "aemia", "pathy", "ectomy", "otomy", "ostomy", "plasty", "scopy",
               "oma", "penia", "cyte", "cytes", "genic", "lysis", "algia", "uria", "rrhea", "rrhage", "plasia",
               "trophy", "megaly", "ptosis", "sclerosis", "gram", "graphy")

_URL = re.compile(r"https?://\S+|www\.\S+")
_LATEX = re.compile(r"\$\$.*?\$\$|\$[^$\n]+\$", re.S)
_CODE = re.compile(r"`[^`\n]*`")
_TAGS = re.compile(r"<<[^>\n]*>>|\[không rõ[^\]]*\]")
_TOKEN = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", re.U)

_spell_cache: dict[str, object] = {}


def _spell():
    if SpellChecker is None:
        return None
    if "en" not in _spell_cache:
        try:
            _spell_cache["en"] = SpellChecker(language="en")
        except Exception:  # noqa: BLE001
            _spell_cache["en"] = None
    return _spell_cache["en"]


def _clean(text: str) -> str:
    for rx in (_LATEX, _CODE, _URL, _TAGS):
        text = rx.sub(" ", text)
    return text


def _check_part(part: str, initial: bool, vocab: set[str], spell,
                correction_cache: dict[str, str | None] | None = None,
                correction_limit: int = 300) -> str | None:
    """Trả về mô tả nếu từ đáng ngờ, None nếu ổn."""
    if len(part) < 3:
        return None
    if part.isupper():  # viết tắt: GHRH, UKPDS
        return None
    if any(c.isupper() for c in part[1:]):  # mRNA, pH, tên riêng viết liền kiểu camel
        return None
    if part[0].isupper() and not initial:  # tên riêng giữa câu: Graves, Basedow
        return None
    low = unicodedata.normalize("NFC", part).lower()
    if low in vocab:
        return None
    if is_vn_syllable(low):
        return None
    if spell is not None:
        try:
            if spell.known([low]):
                return None
        except Exception:  # noqa: BLE001
            pass
    if low.endswith(_MED_SUFFIX):
        return None
    if vn_missing_tone(low):
        return f"{low} (thiếu dấu?)"
    has_vn_mark = any(ord(c) > 127 for c in low)
    if has_vn_mark:
        return low[:40]  # có dấu nhưng không thành âm tiết hợp lệ: sai dấu hoặc dính ký tự
    if spell is not None and len(low) <= 24:
        cache = correction_cache if correction_cache is not None else {}
        if low in cache:
            fix = cache[low]
        elif len(cache) < correction_limit:
            try:
                fix = spell.correction(low)
            except Exception:  # noqa: BLE001
                fix = None
            cache[low] = fix
        else:
            fix = None
        if fix and fix != low:
            return f"{low[:40]}→{fix}"
    return low[:40]


def spell_page(text: str, vocab: set[str], use_spell: bool = True,
               correction_cache: dict[str, str | None] | None = None,
               part_cache: dict[tuple[str, bool], str | None] | None = None) -> list[str]:
    spell = _spell() if use_spell else None
    text = _clean(text)
    found: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        line = re.sub(r"^[\s>#*\-+|0-9.)]+", "", line)  # bỏ ký hiệu đầu dòng markdown
        prev_end_sentence = True
        for m in _TOKEN.finditer(line):
            s, e = m.span()
            before = line[s - 1] if s > 0 else " "
            after = line[e] if e < len(line) else " "
            initial = prev_end_sentence
            gap = line[: s].rstrip()
            prev_end_sentence = False
            if before.isdigit() or after.isdigit() or before == "_" or after == "_":
                continue
            tok = m.group(0)
            if "-" in tok or "'" in tok or "’" in tok:
                if unicodedata.normalize("NFC", tok).lower() in vocab:
                    continue
                parts = re.split(r"[-'’]", tok)
            else:
                parts = [tok]
            for part in parts:
                key = (part, initial)
                if part_cache is not None and key in part_cache:
                    why = part_cache[key]
                else:
                    why = _check_part(part, initial, vocab, spell, correction_cache)
                    if part_cache is not None:
                        part_cache[key] = why
                if why and why not in seen:
                    seen.add(why)
                    found.append(why)
            # câu mới sau . ! ? :
            if re.match(r"\s*[.!?:]", line[e:]):
                prev_end_sentence = True
    return found


# ---------------------------------------------------------------------------
# Phân tích các trang
# ---------------------------------------------------------------------------
def _has_repeat(text: str, n: int = 3) -> bool:
    prev, run = None, 0
    for line in text.splitlines():
        s = re.sub(r"\s+", " ", line).strip()
        if not s:
            continue
        if s == prev:
            run += 1
            if run >= n:
                return True
        else:
            prev, run = s, 1
    return False


def settings_key(max_unclear: int, spell: bool, vocab_path: Path | str | None) -> str:
    """Hash các thiết lập ảnh hưởng đến kết quả kiểm tra."""
    vocab_bytes = b""
    if vocab_path:
        try:
            vocab_bytes = Path(vocab_path).read_bytes()
        except FileNotFoundError:
            pass
    settings = {
        "max_unclear": max_unclear,
        "spell": bool(spell),
        "vocab_sha256": hashlib.sha256(vocab_bytes).hexdigest(),
        "qc_version": QC_VERSION,
    }
    return hashlib.sha256(
        json.dumps(settings, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def analyze_incremental(
    pages: dict[int, str],
    cache: dict[str, Any] | None = None,
    vocab: set[str] | None = None,
    max_unclear: int = 3,
    spell: bool = True,
    vocab_path: Path | str | None = None,
    force_recheck: bool = False,
    progress_callback: Callable[[int, int], None] | None = None,
) -> tuple[dict, dict[str, Any]]:
    """Kiểm tra trang mới/thay đổi và trả kết quả cùng cache được cập nhật."""
    vocab = vocab or set()
    real = {
        n: t.strip()
        for n, t in pages.items()
        if t.strip() and t.strip() != SENTINEL
    }
    settings = settings_key(max_unclear, spell, vocab_path)
    if not isinstance(cache, dict) or cache.get("version") != 1 or cache.get("settings_key") != settings:
        cached_pages: dict[str, Any] = {}
    else:
        cached_pages = cache.get("pages", {})
        if not isinstance(cached_pages, dict):
            cached_pages = {}

    updated_pages: dict[str, Any] = {}
    new_pages: list[tuple[int, str, str]] = []
    for n, text in real.items():
        page_hash = hashlib.sha1(pages[n].encode("utf-8")).hexdigest()
        old = cached_pages.get(str(n))
        if (not force_recheck and isinstance(old, dict)
                and old.get("hash") == page_hash
                and isinstance(old.get("len"), int)
                and isinstance(old.get("repeat"), bool)
                and isinstance(old.get("unclear"), bool)
                and isinstance(old.get("section"), int)
                and isinstance(old.get("spell"), list)
                and isinstance(old.get("checked_at"), str)):
            updated_pages[str(n)] = old
        else:
            new_pages.append((n, text, page_hash))

    checked = len(real)
    new_checked = len(new_pages)
    cached_count = checked - new_checked
    spellchecker = _spell() if spell and new_pages else None
    spell_available = not spell or spellchecker is not None
    if spell and not new_pages:
        spell_available = _spell_cache.get("en", SpellChecker) is not None
    correction_cache: dict[str, str | None] = {}
    part_cache: dict[tuple[str, bool], str | None] = {}
    started = time.monotonic()
    last_progress = started
    for index, (n, text, page_hash) in enumerate(new_pages, 1):
        found = (
            spell_page(
                text,
                vocab,
                use_spell=True,
                correction_cache=correction_cache,
                part_cache=part_cache,
            )
            if spell
            else []
        )
        updated_pages[str(n)] = {
            "hash": page_hash,
            "len": len(text),
            "repeat": _has_repeat(text),
            "unclear": text.count("[không rõ") >= max_unclear,
            "section": text.count("§"),
            "spell": found,
            "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        now = time.monotonic()
        if (progress_callback is not None and new_checked > 1
                and now - last_progress >= 10):
            progress_callback(index, new_checked)
            last_progress = now

    # Shortness is relative to the whole book, so it is intentionally not cached.
    lengths = [record["len"] for record in updated_pages.values()]
    median = statistics.median(lengths) if lengths else 0
    short_cut = max(60, 0.15 * median) if median >= 300 else 0
    res: dict = {
        "checked": checked,
        "new_checked": new_checked,
        "cached": cached_count,
        "short": [],
        "repeat": [],
        "unclear": [],
        "section": {},
        "spell": {},
        "spell_available": spell_available,
    }
    for n in sorted(real):
        record = updated_pages[str(n)]
        if short_cut and record["len"] < short_cut:
            res["short"].append(n)
        if record["repeat"]:
            res["repeat"].append(n)
        if record["unclear"]:
            res["unclear"].append(n)
        if record["section"]:
            res["section"][str(n)] = record["section"]
        if record["spell"]:
            res["spell"][str(n)] = record["spell"]
    updated_cache = {"version": 1, "settings_key": settings, "pages": updated_pages}
    return res, updated_cache


def analyze(pages: dict[int, str], vocab: set[str] | None = None, max_unclear: int = 3,
            spell: bool = True) -> dict:
    """Phân tích toàn bộ trang (API cũ, giữ nguyên cấu trúc báo cáo)."""
    res, _ = analyze_incremental(
        pages,
        vocab=vocab,
        max_unclear=max_unclear,
        spell=spell,
    )
    return res


def _rng(nums: list[int]) -> str:
    nums = sorted(nums)
    parts, start, prev = [], None, None
    for n in nums:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            parts.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = n
    if start is not None:
        parts.append(f"{start}-{prev}" if start != prev else str(start))
    return ", ".join(parts)


def format_report(res: dict, max_pages: int = 30, max_tokens: int = 6, brief: bool = False) -> list[str]:
    lines = [f"  🔎 Kiểm tra chất lượng (offline, không dùng AI) trên {res['checked']} trang:"]
    issues = False
    if res["short"]:
        issues = True
        lines.append(f"    - Trang ngắn bất thường ({len(res['short'])}): {_rng(res['short'])}")
    if res["repeat"]:
        issues = True
        lines.append(f"    - Lặp dòng liên tiếp từ 3 lần ({len(res['repeat'])}): {_rng(res['repeat'])}")
    if res["unclear"]:
        issues = True
        lines.append(f"    - Nhiều thẻ [không rõ] ({len(res['unclear'])}): {_rng(res['unclear'])}")
    section = res.get("section", {})
    if section:
        issues = True
        total = sum(section.values())
        lines.append(
            f"    - Còn sót ký tự §: {total} ký tự trên {len(section)} trang "
            f"({_rng([int(page) for page in section])})"
        )
    sp = res["spell"]
    if sp:
        issues = True
        limit = 10 if brief else max_pages
        lines.append(f"    - Nghi sai chính tả/dấu ở {len(sp)} trang (kèm gợi ý nếu có):")
        for n in sorted(sp, key=int)[:limit]:
            toks = sp[n]
            more = f" … (+{len(toks) - max_tokens})" if len(toks) > max_tokens else ""
            lines.append(f"        trang {n}: " + ", ".join(f'"{t}"' for t in toks[:max_tokens]) + more)
        if len(sp) > limit:
            lines.append(f"        … và {len(sp) - limit} trang khác (xem mục _warnings trong sources.json)")
    if not res.get("spell_available", True):
        lines.append("    (chưa cài pyspellchecker: bỏ qua kiểm tra từ tiếng Anh)")
    if not issues:
        lines.append("    Không thấy bất thường.")
    return lines
