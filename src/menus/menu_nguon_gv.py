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

Dùng lại giao diện chung (src/core/ui.py) và các hàm chạy lệnh của menu.py.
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
from src.core import common, ui
from src.core.prompts import render_prompt
from src.core.quality_check import slugify_vi


def has_key():
    """Có GEMINI_API_KEY chưa (menu.py cũ chưa có hàm này thì coi như chưa)."""
    return bool(m.has_key()) if hasattr(m, "has_key") else False


choose = ui.choose  # hộp chọn nhanh dùng chung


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


yes = ui.yes


def need_key():
    if not has_key():
        ui.error("Chưa có GEMINI_API_KEY.", "Chọn [9] trong menu này để đặt key.")
        return False
    return True


# ------------------------------------------------------------------ các việc
def do_transcript():
    m.clear()
    ui.heading("Transcript audio / video")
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
        if audio_paths == []:
            ui.warn("Không có file audio hợp lệ; đã hủy.", lead=True)
            return
        if audio_paths is None:
            return
        audio = str(audio_paths[0])
        lang = m.ask("  Ngôn ngữ (vi / en) [vi]: ") or "vi"
        out = m.ask("  Thư mục kết quả [workspace/transcripts]: ") or str(common.TRANSCRIPTS_DIR)
        title = m.ask("  Tiêu đề (Enter = tên file): ")
        if not m.has_groq_key():
            ui.error("Chưa có GROQ_API_KEYS.", "Đặt trong .env hoặc menu chính [5] → [15].")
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
        ui.error("Chưa có GROQ_API_KEYS.", "Đặt trong .env hoặc menu chính [5] → [15].")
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
            ui.warn("Đường dẫn slide không hợp lệ; đã hủy luồng transcript.", lead=True)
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
    ui.heading("Slide → Markdown (Gemini)")
    if not need_key():
        return
    input_defaults, _ = common.resolve_inputs(
        "slides_to_md_input", common.SLIDES_OUT_DIR, None
    )
    paths = common.prompt_dropped_paths(
        "  Chọn file hoặc thư mục slide (.pptx / .ppt / .pdf):",
        "any",
        [".pptx", ".ppt", ".pdf"],
        True,
        " | ".join(map(str, input_defaults)),
    )
    if paths == []:
        ui.warn("Không có file hoặc thư mục slide hợp lệ; đã hủy.", lead=True)
        return
    if paths is None:
        paths = input_defaults
        valid_paths = []
        for path in paths:
            valid, rejected = common.validate_paths(
                [path], kind="any", exts=[".pptx", ".ppt", ".pdf"]
            )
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
        paths = valid_paths
        if not paths:
            ui.error("Input slide mặc định không hợp lệ.", "Kiểm tra slides_to_md_input trong config/dir.txt.", lead=True)
            return
    output_default, _ = common.resolve_dir(
        "slides_to_md_output", common.SLIDES_OUT_DIR
    )
    output_paths = common.prompt_dropped_paths(
        "  Chọn thư mục kết quả để tiếp tục checkpoint:",
        "dir",
        None,
        False,
        output_default,
    )
    if output_paths == []:
        ui.warn("Đường dẫn thư mục kết quả không hợp lệ; đã hủy.", lead=True)
        return
    output_dir = output_paths[0] if output_paths else output_default
    model = m.ask("  Model Gemini (Enter = cấu hình mặc định): ")
    args = ["src/ingest/slides_to_md.py", *(str(path) for path in paths), "-o", str(output_dir)]
    if model:
        args.extend(["--model", model])
    _exec_uv(*args)


def do_upload():
    m.clear()
    ui.heading("Tải nguồn .md lên notebook")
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
    default_keys = {
        "SGK": ("process_book_output", common.OUTPUT_MD_DIR),
        "GV": ("build_transcript_output", common.TRANSCRIPTS_DIR),
        "SLIDE": ("slides_to_md_output", common.SLIDES_OUT_DIR),
    }
    default_key, fallback = default_keys[prefix]
    input_default, _ = common.resolve_dir(default_key, fallback)
    paths = common.prompt_dropped_paths(
        "  Chọn file hoặc thư mục Markdown:",
        "any",
        [".md"],
        False,
        input_default,
    )
    if paths == []:
        ui.warn("Không có file hoặc thư mục Markdown hợp lệ; đã hủy.", lead=True)
        return
    if paths is None:
        valid, rejected = common.validate_paths(
            [input_default], kind="any", exts=[".md"]
        )
        if not valid:
            path_text, reason = rejected[0] if rejected else (str(input_default), "Đường dẫn không hợp lệ")
            ui.error(
                "Thư mục nguồn mặc định không hợp lệ:",
                f"{path_text} — {reason}. Sửa {default_key} trong config/dir.txt.",
                lead=True,
            )
            return
        p = str(valid[0])
    else:
        p = str(paths[0])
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
    ui.heading("Giảng bài hàng loạt theo nguồn")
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
    ui.heading("Hỏi một bài")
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
    ui.heading("Kiểm tra note của tôi so với nguồn")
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
    if paths == []:
        ui.warn("File note không hợp lệ; đã hủy.", lead=True)
        return
    if paths is None:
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
    ui.heading("Quiz / flashcards / mindmap / infographic theo nguồn")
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
    ui.heading("Tạo ANKI MP/GPB/CDHA từ Slide")
    ui.steps(
        [
            "Xuất slide PowerPoint ra PDF, giữ nguyên font tiếng Việt.",
            "Mở Gemini hoặc Claude, tạo Gem/chat mới; dán prompt dưới đây vào Instructions hoặc đầu chat.",
            'Đính kèm PDF cùng prompt và gửi: "Tạo thẻ cho file này". '
            "Bộ dài thì chia 20-30 trang mỗi lần.",
            "Copy khối TSV vào file .txt; trong Anki chọn File → Import, "
            "chọn Tab và bật cho phép HTML.",
            "Gắn ảnh bằng Image Occlusion trong Anki; duyệt kỹ các thẻ gắn [suy luận].",
        ]
    )
    print()
    ui.divider("BẮT ĐẦU PROMPT")
    print(render_prompt("anki_skill"))
    ui.divider("KẾT THÚC PROMPT")


# ------------------------------------------------------------------ menu
def build_sections():
    """Nhãn và hành vi của từng phím nằm cạnh nhau, không phải đồng bộ hai danh sách."""
    return [
        ui.Section(
            "Nhập nguồn",
            [
                ui.Item("1", "Transcript từ video YouTube (Whisper)", action=do_transcript),
                ui.Item("2", "Slide (.pptx/.pdf) → Markdown (Gemini)", action=do_slides),
                ui.Item(
                    "3",
                    "Tải nguồn .md lên notebook (gắn tag [SGK]/[GV]/[SLIDE])",
                    action=do_upload,
                ),
            ],
        ),
        ui.Section(
            "Tạo từ nguồn",
            [
                ui.Item("4", "Tạo ANKI MP/GPB/CDHA từ Slide", action=do_anki),
                ui.Item("5", "Giảng bài hàng loạt theo nguồn", action=do_batch),
                ui.Item("6", "Hỏi một bài (sách / giảng viên / cả hai)", action=do_ask),
                ui.Item("7", "Kiểm tra note của tôi so với nguồn", action=do_check_note),
                ui.Item("8", "Quiz / flashcards / mindmap / infographic", action=do_artifacts),
            ],
        ),
        ui.Section(
            "Thiết lập",
            [
                ui.Item(
                    "9",
                    "Đặt GEMINI_API_KEY",
                    action=lambda: m.md_set_key(pause_on_success=False),
                ),
                ui.Item("10", "Mở thư mục kết quả", action=lambda: m.open_folder(m.out_root())),
            ],
        ),
    ]


def main_menu():
    sections = build_sections()
    handlers = ui.menu_actions(sections)
    last_key = max(int(key) for key in handlers)
    while True:
        m.clear()
        ui.render_menu(
            "SLIDE, VIDEO BÀI GIẢNG GIẢNG VIÊN",
            sections,
            status=[("Notebook", m.id_short()), ("Gemini key", m.yn(has_key()))],
        )
        ch = ui.choice(f"0-{last_key}")
        if ch in ("0", "q"):
            return
        if ch in handlers:
            ui.run_action(handlers[ch], after=common.wait_for_menu)


if __name__ == "__main__":
    try:
        main_menu()
    except KeyboardInterrupt:
        print()
