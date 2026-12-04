# /// script
# requires-python = ">=3.10"
# dependencies = ["rich>=15.0.0"]
# ///
import sys
from pathlib import Path as _Path

_DOCMINT_REPO_BOOTSTRAP = True
_DOCMINT_ROOT = next(
    (
        d
        for d in (_Path(__file__).resolve(), *_Path(__file__).resolve().parents)
        if (d / ".git").exists()
    ),
    _Path.cwd(),
)
if str(_DOCMINT_ROOT) not in sys.path:
    sys.path.insert(0, str(_DOCMINT_ROOT))
"""
Menu phụ: nguồn giảng viên (transcript, slide), tải nguồn lên notebook, giảng/kiểm tra theo nguồn.

    uv run menu_nguon_gv.py

Dùng lại các hàm vẽ khung/chạy lệnh của menu.py (phải nằm cùng thư mục).
Muốn gắn vào menu chính: xem mục "Gắn vào menu.py" trong README_nguon_gv.md.
"""
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import menu as m
from src.core import common
from src.core.prompts import render_prompt
from src.core.quality_check import slugify_vi


def has_key():
    """Có GEMINI_API_KEY chưa (menu.py cũ chưa có hàm này thì coi như chưa)."""
    return bool(m.has_key()) if hasattr(m, "has_key") else False


def choose(title, options):
    """options: {'1': ('nhãn', giá_trị)}. Trả về giá trị hoặc None nếu bỏ qua."""
    print(f"\n  {title}")
    for k, (label, _) in options.items():
        print(f"    [{k}] {label}")
    ch = m.ask("  Chọn: ")
    return options[ch][1] if ch in options else None


def _exec_uv(*args):
    return m.exec_uv(*args, pause_on_error=False)


def _lesson_label(value):
    label = unicodedata.normalize("NFC", value.strip())
    if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", label):
        return label.replace("-", " ").title()
    return label


def pick_mode():
    return choose(
        "Nguồn dùng để giảng:",
        {
            "1": ("Chỉ sách [SGK]", "sach"),
            "2": ("Chỉ giảng viên [GV] + [SLIDE]", "giaovien"),
            "3": ("Cả hai (sách + giảng viên)", "ca_hai"),
        },
    )


def yes(prompt, default=False):
    a = m.ask(f"  {prompt} [{'Y/n' if default else 'y/N'}] ").lower()
    return default if not a else a.startswith("y")


def need_key():
    if not has_key():
        print(
            f"  {m.RD}Chưa có GEMINI_API_KEY.{m.R} Chọn [8] trong menu này để đặt key."
        )
        return False
    return True


# ------------------------------------------------------------------ các việc
def do_transcript():
    m.clear()
    print(f"{m.B}== Transcript audio / video =={m.R}")
    print("  Chép bằng Groq Whisper, rồi Gemini làm sạch thuật ngữ y khoa.")
    print("  Cần GROQ_API_KEYS (và ffmpeg).\n")
    source = choose(
        "Nguồn audio:",
        {
            "1": ("File audio đã tải sẵn (.m4a / .mp3)", "audio"),
            "2": ("Video hoặc playlist YouTube", "youtube"),
        },
    )
    if not source:
        return
    if source == "audio":
        audio_paths = common.prompt_dropped_paths(
            "  Chọn file audio (.m4a / .mp3):",
            "file",
            [".m4a", ".mp3"],
            False,
            "hủy",
        )
        if not audio_paths:
            return
        audio = str(audio_paths[0])
        lang = m.ask("  Ngôn ngữ (vi / en) [vi]: ") or "vi"
        out = m.ask("  Thư mục kết quả [workspace/transcripts]: ") or str(common.TRANSCRIPTS_DIR)
        title = m.ask("  Tiêu đề (Enter = tên file): ")
        if not m.has_groq_key():
            print(
                f"  {m.RD}Chưa có GROQ_API_KEYS.{m.R} Đặt trong .env hoặc menu chính [5] → [15]."
            )
            return
        args = ["--audio", audio, "--lang", lang, "--out", out]
        if title:
            args += ["--title", title]
        if yes("Chép lại audio, bỏ cache cũ?"):
            args.append("--upgrade-stt")
        _exec_uv("src/ingest/transcripts/get_medical_transcript.py", *args)
        return

    print("  Link playlist cũng được.\n")
    url = m.ask("  Link video hoặc playlist YouTube (Enter để hủy): ")
    if not url:
        return
    lang = m.ask("  Ngôn ngữ (vi / en) [vi]: ") or "vi"
    extra = []
    if yes("Dùng phụ đề YouTube (yt-dlp) thay cho Groq?"):
        extra += ["--backend", "subs"]
    elif not m.has_groq_key():
        print(
            f"  {m.RD}Chưa có GROQ_API_KEYS.{m.R} Đặt trong .env hoặc menu chính [5] → [15]."
        )
        return
    else:
        slide_paths = common.prompt_dropped_paths(
            "  Chọn file slide Markdown để đối chiếu thuật ngữ:",
            "file",
            [".md"],
            False,
            "bỏ qua",
        )
        if slide_paths == []:
            return
        if slide_paths:
            extra += ["--slides", str(slide_paths[0])]
        if yes("Chép lại audio, bỏ cache cũ?"):
            extra.append("--upgrade-stt")
    _exec_uv(
        "src/ingest/transcripts/get_medical_transcript.py",
        "--url",
        url,
        "--lang",
        lang,
        *extra,
    )


def do_slides():
    m.clear()
    print(f"{m.B}== Slide → Markdown (Gemini) =={m.R}")
    if not need_key():
        return
    paths = common.prompt_dropped_paths(
        "  Chọn file hoặc thư mục slide (.pptx / .ppt / .pdf):",
        "any",
        [".pptx", ".ppt", ".pdf"],
        False,
        "hủy",
    )
    if not paths:
        return
    output_paths = common.prompt_dropped_paths(
        "  Chọn thư mục kết quả để tiếp tục checkpoint:",
        "dir",
        None,
        False,
        common.SLIDES_OUT_DIR,
    )
    if output_paths == []:
        return
    output_dir = output_paths[0] if output_paths else common.SLIDES_OUT_DIR
    model = m.ask("  Model Gemini (Enter = cấu hình mặc định): ")
    args = ["src/ingest/slides_to_md.py", str(paths[0]), "-o", str(output_dir)]
    if model:
        args.extend(["--model", model])
    _exec_uv(*args)


def do_upload():
    m.clear()
    print(f"{m.B}== Tải nguồn .md lên notebook =={m.R}")
    if not m.need_uv() or not m.need_id():
        return
    prefix = choose(
        "Loại nguồn (quyết định tiền tố tên):",
        {
            "1": ("Sách giáo khoa  -> [SGK]", "SGK"),
            "2": ("Transcript giảng viên -> [GV]", "GV"),
            "3": ("Slide (*.notebooklm.md) -> [SLIDE]", "SLIDE"),
        },
    )
    if not prefix:
        return
    hints = {
        "SGK": str(common.OUTPUT_MD_DIR),
        "GV": str(common.TRANSCRIPTS_DIR),
        "SLIDE": str(common.SLIDES_OUT_DIR),
    }
    paths = common.prompt_dropped_paths(
        "  Chọn file hoặc thư mục Markdown:",
        "any",
        [".md"],
        False,
        hints[prefix],
    )
    if paths == []:
        return
    p = str(paths[0]) if paths else hints[prefix]
    args = ["src/ingest/upload_sources.py", "--prefix", prefix, p]
    merge = m.ask("  Gộp tất cả thành MỘT nguồn tên (Enter = không gộp): ")
    if merge:
        args += ["--merge-as", merge]
    dry = yes("Chỉ xem kế hoạch, chưa tải lên (--dry-run)?", default=True)
    if dry:
        args.append("--dry-run")
    _exec_uv(*args)


def do_batch():
    m.clear()
    print(f"{m.B}== Giảng bài hàng loạt theo nguồn =={m.R}")
    if not m.need_uv() or not m.need_id():
        return
    mode = pick_mode()
    if not mode:
        return
    print(
        f"  Danh sách bài: {m.pick_list(common.GIANG_BAI_FILE.name)} (sửa ở mục Giảng bài của menu chính)"
    )
    extra = []
    if yes("Chạy thử 1 bài đầu tiên (--test)?", default=True):
        extra.append("--test")
    if m.S.get("obs"):
        extra += ["--obsidian", "--book", m.S["book"]]
    if yes("XOÁ lịch sử chat trước mỗi bài (không khôi phục được)?"):
        extra.append("--new-each")
    _exec_uv("src/notebook/giang_hang_loat.py", mode, *extra)


def do_ask():
    m.clear()
    print(f"{m.B}== Hỏi một bài =={m.R}")
    if not m.need_uv() or not m.need_id():
        return
    lesson = _lesson_label(m.ask("  Tên bài (Enter để hủy): "))
    if not lesson:
        return
    mode = pick_mode()
    if not mode:
        return
    out = m.out_root() / "hoi_nguon" / f"{slugify_vi(lesson, fallback='bai-hoc')} ({mode}).md"
    if out.exists():
        print(f"  File đã tồn tại, giữ nguyên: {out}")
        return
    rc = _exec_uv("src/notebook/ask_notebook.py", mode, lesson, "-o", str(out))
    if rc == 0:
        print(f"\n  File: {out}")


def do_check_note():
    m.clear()
    print(f"{m.B}== Kiểm tra note của tôi so với nguồn =={m.R}")
    if not m.need_uv() or not m.need_id():
        return
    lesson = _lesson_label(m.ask("  Tên bài (Enter để hủy): "))
    if not lesson:
        return
    paths = common.prompt_dropped_paths(
        "  Chọn file note (.txt/.md):",
        "file",
        [".txt", ".md"],
        False,
        "hủy",
    )
    if not paths:
        return
    note = paths[0]
    out = (
        m.out_root()
        / "hoi_nguon"
        / f"{slugify_vi(lesson, fallback='bai-hoc')} (kiem tra note).md"
    )
    if out.exists():
        print(f"  File đã tồn tại, giữ nguyên: {out}")
        return
    rc = _exec_uv(
        "src/notebook/ask_notebook.py",
        "kiemtra_note",
        lesson,
        "--note",
        str(note),
        "-o",
        str(out),
    )
    if rc == 0:
        print(f"\n  File: {out}")


def do_artifacts():
    m.clear()
    print(f"{m.B}== Quiz / flashcards / mindmap / infographic theo nguồn =={m.R}")
    if not m.need_uv() or not m.need_id():
        return
    kind = choose(
        "Loại cần tạo:",
        {
            "1": ("Quiz", "quiz"),
            "2": ("Flashcards", "flashcards"),
            "3": ("Mindmap", "mindmap"),
            "4": ("Infographic", "infographic"),
        },
    )
    if not kind:
        return
    lesson = m.ask("  Tên bài (Enter để hủy): ")
    if not lesson:
        return
    mode = pick_mode()
    if not mode:
        return
    _exec_uv("src/notebook/generate_artifacts.py", kind, lesson, "--source", mode)


def do_anki():
    m.clear()
    print(f"{m.B}== Tạo ANKI MP/GPB/CDHA từ Slide =={m.R}")
    print("  1. Xuất slide PowerPoint ra PDF, giữ nguyên font tiếng Việt.")
    print(
        "  2. Mở Gemini hoặc Claude, tạo Gem/chat mới; dán prompt dưới đây vào Instructions hoặc đầu chat."
    )
    print(
        '  3. Đính kèm PDF cùng prompt và gửi: "Tạo thẻ cho file này". '
        "Bộ dài thì chia 20-30 trang mỗi lần."
    )
    print(
        "  4. Copy khối TSV vào file .txt; trong Anki chọn File → Import, "
        "chọn Tab và bật cho phép HTML."
    )
    print(
        "  5. Gắn ảnh bằng Image Occlusion trong Anki; duyệt kỹ các thẻ gắn [suy luận]."
    )
    print("\n  === BẮT ĐẦU PROMPT ===\n")
    print(render_prompt("anki_skill"))
    print("\n  === KẾT THÚC PROMPT ===")


# ------------------------------------------------------------------ menu
def main_menu():
    while True:
        m.clear()
        m.draw_menu(
            "SLIDE, VIDEO BÀI GIẢNG GIẢNG VIÊN",
            [
                f"INFO:Notebook: {m.id_short()} | Gemini key: {m.yn(has_key())}",
                "MID",
                "1|Transcript từ video YouTube (Whisper)",
                "2|Slide (.pptx/.pdf) → Markdown (Gemini)",
                "3|Tải nguồn .md lên notebook (gắn tag [SGK]/[GV]/[SLIDE])",
                "SEP",
                "4|Tạo ANKI MP/GPB/CDHA từ Slide",
                "5|Giảng bài hàng loạt theo nguồn",
                "6|Hỏi một bài (sách / giảng viên / cả hai)",
                "7|Kiểm tra note của tôi so với nguồn",
                "8|Quiz / flashcards / mindmap / infographic",
                "SEP",
                "9|Đặt GEMINI_API_KEY",
                "10|Mở thư mục kết quả",
                "SEP",
                "0|Quay lại",
            ],
        )
        ch = m.ask("  Nhập lựa chọn của bạn [0-10] : ").lower()
        handlers = {
            "1": do_transcript,
            "2": do_slides,
            "3": do_upload,
            "4": do_anki,
            "5": do_batch,
            "6": do_ask,
            "7": do_check_note,
            "8": do_artifacts,
            "9": lambda: m.md_set_key(pause_on_success=False),
            "10": lambda: m.open_folder(m.out_root()),
        }
        if ch in ("0", "q"):
            return
        if ch in handlers:
            try:
                handlers[ch]()
            except Exception as exc:
                print(f"\n  {m.RD}Chức năng gặp lỗi: {type(exc).__name__}: {exc}{m.R}")
            finally:
                common.wait_for_menu()


if __name__ == "__main__":
    try:
        main_menu()
    except KeyboardInterrupt:
        print()
