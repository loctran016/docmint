# /// script
# requires-python = ">=3.10"
# dependencies = ["rich>=15.0.0"]
# ///
import sys
from pathlib import Path as _Path
_DOCMINT_REPO_BOOTSTRAP = True
_DOCMINT_ROOT = next((d for d in (_Path(__file__).resolve(), *_Path(__file__).resolve().parents)
                      if (d / ".git").exists()), _Path.cwd())
if str(_DOCMINT_ROOT) not in sys.path:
    sys.path.insert(0, str(_DOCMINT_ROOT))
"""
Menu phụ [21] (Developing, chạy menu.py --full): lớp biên tập văn phong (bien_tap.py).

    uv run menu_bien_tap.py

Dùng lại giao diện chung (src/core/ui.py) và các hàm chạy lệnh của menu.py.
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import menu as m
from src.core import common, ui

STYLE = common.BIEN_TAP_STYLE_FILE


yes = ui.yes


def dirs():
    root = m.out_root()
    return root / "giang_bai", root / "raw", root / "polished"


def count_md(d):
    return sum(1 for p in Path(d).glob("*.md") if not p.name.startswith("_")) if Path(d).is_dir() else 0


def run_bt(*extra):
    if not m.need_uv():
        return
    if S()["bt_backend"] == "api" and not m.has_key():
        ui.error(
            "Chưa có GEMINI_API_KEYS.",
            "Đặt ở menu chính [5] rồi mục [7], hoặc chọn backend web ở mục [6] bên dưới.",
        )
        return
    flags = ["--backend", S()["bt_backend"], "--thinking", S()["bt_thinking"]]
    if S()["bt_model"]:
        flags += ["--model", S()["bt_model"]]
    if not S()["bt_summary"]:
        flags.append("--no-summary")
    pre = ["--with", "gemini-webapi"] if S()["bt_backend"] == "web" else []
    m.exec_uv(*pre, "src/llm/bien_tap.py", *flags, *extra)


def S():
    return m.S


def main_menu():
    while True:
        m.clear()
        raw_in, raw, pol = dirs()
        ui.render_menu(
            "BIÊN TẬP VĂN PHONG",
            [
                ui.Section(
                    "Chạy",
                    [
                        ui.Item("1", "Chạy thử (2 phần đầu của file đầu tiên, không lưu)"),
                        ui.Item("2", "Biên tập toàn bộ thư mục giang_bai"),
                        ui.Item("3", "Chọn file theo tên"),
                        ui.Item("4", "Làm lại, bỏ cache (--force)"),
                    ],
                ),
                ui.Section(
                    "Thiết lập",
                    [
                        ui.Item("5", f"Sửa khung văn phong ({common.BIEN_TAP_STYLE_FILE.name})"),
                        ui.Item("6", "Đổi backend (api / web)", state=S()["bt_backend"]),
                        ui.Item(
                            "7",
                            "Đặt model",
                            state=m.short(S()["bt_model"] or "mặc định", 18),
                        ),
                        ui.Item("8", "Đổi mức suy luận", state=S()["bt_thinking"]),
                        ui.Item("9", "Dòng Tóm ý cuối mục", state=m.onoff(S()["bt_summary"])),
                    ],
                ),
                ui.Section(
                    "Kết quả",
                    [
                        ui.Item("10", "Xem báo cáo gần nhất"),
                        ui.Item("11", "Mở thư mục polished"),
                    ],
                ),
            ],
            status=[
                ("Thô (NotebookLM)", count_md(raw_in)),
                ("raw/", count_md(raw)),
                ("polished/", count_md(pol)),
                ("Groq dự phòng", m.yn(m.has_groq_key())),
            ],
        )
        ch = ui.choice()
        if ch == "1":
            run_bt("--test")
            m.pause()
        elif ch == "2":
            run_bt()
            m.pause()
        elif ch == "3":
            name = m.ask("  Một phần tên file (ví dụ NÔN): ")
            if name:
                run_bt("--match", name)
                m.pause()
        elif ch == "4":
            if yes("Bỏ cache và biên tập lại TẤT CẢ?"):
                run_bt("--force")
                m.pause()
        elif ch == "5":
            m.edit_file(STYLE)
        elif ch == "6":
            m.cycle("bt_backend")
            if S()["bt_backend"] == "web":
                print("  Backend web dùng gemini-webapi (không chính thức) với cookie của tài khoản Google.")
                print("  Đặt GEMINI_SECURE_1PSID và GEMINI_SECURE_1PSIDTS trong .env. Xem README mục 15.")
                m.pause()
        elif ch == "7":
            v = re.sub(r"\s+", "", m.ask("  Model (nhiều model cách nhau dấu phẩy; Enter = mặc định): "))
            if re.fullmatch(r"[A-Za-z0-9._,-]*", v):
                S()["bt_model"] = v
                m.save_settings()
        elif ch == "8":
            m.cycle("bt_thinking")
        elif ch == "9":
            m.toggle("bt_summary")
        elif ch == "10":
            m.view_text(dirs()[2] / "_bao_cao.md")
            m.pause()
        elif ch == "11":
            m.open_folder(dirs()[2])
        elif ch in ("0", "q"):
            return


if __name__ == "__main__":
    try:
        main_menu()
    except KeyboardInterrupt:
        print()
