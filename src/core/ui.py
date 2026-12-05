"""
Thành phần giao diện terminal dùng chung (rich) cho menu.py, menu_bien_tap.py, menu_nguon_gv.py.

Module chỉ phụ thuộc `rich` và thư viện chuẩn, không import gì khác trong repo,
nên menu nào cũng dùng lại được:

    from src.core import ui

    ui.clear()
    ui.render_menu(
        "PDF → MARKDOWN",
        [ui.Section("Chạy", [ui.Item("1", "Chạy thử"), ui.Item("6", "Chia file", state="BẬT")])],
        status=[("Key", "có"), ("Model", "mặc định")],
    )
    ch = ui.choice()

Các nhóm thành phần:
    Nhận diện    logo(), STAR, APP_NAME
    Dữ liệu      Item, Section, menu_actions()
    Khối menu    render_menu(), hero_panel(), compact_header(), status_grid(), section_panel(), footer()
    Màn hình     heading(), checklist(), kv_panel(), notes_panel(), side_by_side(), stack(), divider(), steps()
    Thông báo    say(), ok(), error(), warn(), hint(), command()
    Nhập liệu    ask(), yes(), choice(), choose(), run_action()
    Tương thích  draw_legacy()  (định dạng entries cũ: 'phím|nhãn', SEP, MID, INFO:, CTR:)

Quy ước quan trọng: mọi chuỗi hiển thị đều đi qua rich.text.Text, không qua markup,
nên nhãn có dấu ngoặc vuông như "[SGK]", "[1]", "[y/N]" luôn in nguyên văn.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from itertools import combinations
from typing import Callable, Iterable, Sequence

from rich.console import Console, Group, RenderableType
from rich.padding import Padding
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

# ------------------------------------------------------------------ nhận diện
APP_NAME = "DOCMINT"
APP_TAGLINE = "DOCUMENT WORKSPACE"

THEME = Theme(
    {
        "brand": "bold bright_blue",
        "star": "bold gold1",
        "key": "bold cyan",
        "label": "bold cyan",
        "val": "cyan",
        "on": "bold green",
        "off": "dim",
        "ok": "bold green",
        "err": "bold red",
        "warn": "bold yellow",
        "muted": "dim",
    }
)

console = Console(theme=THEME, highlight=False)

# Ký hiệu có phương án thay thế cho terminal không hỗ trợ UTF-8.
UNICODE = (console.encoding or "").lower().replace("-", "").startswith("utf")
STAR = "✦" if UNICODE else "*"
MARK_OK = "✔" if UNICODE else "OK"
MARK_BAD = "✘" if UNICODE else "x"
DOT = "●" if UNICODE else "o"
ARROW = "→" if UNICODE else "->"
MID_DOT = "·" if UNICODE else "-"
CRUMB = "›" if UNICODE else ">"

# Ngôi sao 4 cánh, tô gradient vàng → cam từ trên xuống.
_LOGO_UNICODE = (
    ("     ╷     ", "bright_yellow"),
    ("    ╱ ╲    ", "gold1"),
    ("──<  ✦  >──", "orange1"),
    ("    ╲ ╱    ", "gold1"),
    ("     ╵     ", "bright_yellow"),
)
_LOGO_ASCII = (
    ("    .    ", "gold1"),
    ("  - * -  ", "orange1"),
    ("    '    ", "gold1"),
)


def logo() -> Text:
    """Ngôi sao nhiều dòng, dùng cho banner."""
    art = _LOGO_UNICODE if UNICODE else _LOGO_ASCII
    text = Text(no_wrap=True)
    for index, (line, style) in enumerate(art):
        if index:
            text.append("\n")
        text.append(line, style=style)
    return text


def path_status(message: str):
    """Tạo trạng thái kiểm tra đường dẫn với spinner chuẩn của giao diện."""
    return console.status(Text(message), spinner="arc")


def path_result(path, *, valid: bool, detail: str | None = None) -> None:
    """In kết quả kiểm tra đường dẫn an toàn với mọi ký tự trong tên path."""
    marker = "✔" if valid else "✘"
    line = Text(f"{marker} {path}", style="ok" if valid else "err", no_wrap=True)
    if detail:
        line.append(f"  ({detail})", style="err")
    console.print(line, soft_wrap=True)


# ------------------------------------------------------------------ dữ liệu menu
@dataclass
class Item:
    """Một dòng trong menu. `state` hiện ở bên phải (BẬT/TẮT, giá trị đang chọn...).

    `submenu=True`: mục mở một menu con; thoát bình thường thì về menu chính
    ngay, không cần bấm thêm Enter.
    """

    key: str
    label: str
    state: str | None = None
    note: str | None = None
    action: Callable[[], object] | None = None
    submenu: bool = False


@dataclass
class Section:
    """Một khối (panel) gồm các Item. `title` có thể để trống."""

    title: str | None
    items: list[Item] = field(default_factory=list)


def menu_actions(sections: Iterable[Section]) -> dict[str, Callable[[], object]]:
    """Gom {phím: hàm} từ các Item có `action`, để một nơi duy nhất khai báo cả nhãn lẫn hành vi."""
    return {
        item.key: item.action
        for section in sections
        for item in section.items
        if item.action is not None
    }


def state_style(value: object) -> str:
    """Màu theo ý nghĩa của giá trị trạng thái; chuỗi khác trả về '' (không tô)."""
    v = str(value).strip()
    if v in ("BẬT", "có"):
        return "on"
    if v == "TẮT":
        return "off"
    if v == "chưa" or v.startswith("(chưa"):
        return "warn"
    return ""


# ------------------------------------------------------------------ màn hình
def clear() -> None:
    if console.is_terminal:
        console.clear()


# ------------------------------------------------------------------ khối dựng menu
def status_grid(items: Sequence[tuple[str, str]], columns: int | None = None) -> Table:
    """Lưới 'nhãn: giá trị'. Số cột tự chọn theo độ rộng terminal."""
    if columns is None:
        columns = 3 if console.width >= 120 else 2 if console.width >= 70 else 1
    columns = max(1, min(columns, len(items) or 1))
    grid = Table.grid(expand=True, padding=(0, 2))
    for _ in range(columns):
        grid.add_column(ratio=1)
    for start in range(0, len(items), columns):
        cells = []
        for label, value in items[start : start + columns]:
            cell = Text()
            if label:
                cell.append(f"{label}: ", style="label")
            cell.append(str(value), style=state_style(value))
            cells.append(cell)
        grid.add_row(*cells)
    return grid


def hero_panel(
    title: str,
    *,
    state: str = "Sẵn sàng",
    env: str | None = None,
    status: Sequence[tuple[str, str]] | None = None,
    panel_title: str = "Tổng quan",
) -> Panel:
    """Banner đầu menu chính: logo ngôi sao + tên ứng dụng + trạng thái."""
    ready = Text.assemble((f"{DOT} ", "on"), (state, "on"))
    if env:
        ready.append(f"  {MID_DOT}  {env}", style="muted")
    info = Group(
        Text.assemble((APP_NAME, "brand"), (f"  {MID_DOT}  {APP_TAGLINE}", "muted")),
        Text(title, style="bold"),
        ready,
    )
    if console.width >= 70:
        top: RenderableType = Table.grid(expand=True, padding=(0, 2))
        top.add_column(no_wrap=True, vertical="middle")
        top.add_column(ratio=1, vertical="middle")
        top.add_row(logo(), info)
    else:
        top = info
    parts: list[RenderableType] = [top]
    if status:
        parts += [Text("TRẠNG THÁI", style="bold dim"), status_grid(status)]
    body = Group(*parts)
    return Panel(
        body,
        title=panel_title,
        title_align="left",
        border_style="bright_blue",
        padding=(0, 1),
    )


def compact_header(
    title: str,
    status: Sequence[tuple[str, str]] | None = None,
    crumb: str = APP_NAME,
) -> None:
    """Đầu menu phụ: '✦ DOCMINT › Tên menu', kèm lưới trạng thái nếu có."""
    head = Text.assemble(
        (f"{STAR} ", "star"),
        (crumb, "brand"),
        (f" {CRUMB} ", "muted"),
        (title, "bold"),
    )
    if status:
        console.print(
            Panel(
                status_grid(status),
                title=head,
                title_align="left",
                border_style="bright_blue",
                padding=(0, 1),
            )
        )
    else:
        console.print(Rule(head, style="bright_blue", align="left"))


def section_panel(section: Section, border_style: str = "blue") -> Panel:
    """Một khối phím + nhãn (+ trạng thái ở bên phải nếu có)."""
    has_state = any(item.state is not None for item in section.items)
    grid = Table.grid(expand=True, padding=(0, 1))
    grid.add_column(justify="right", no_wrap=True, style="key")
    grid.add_column(ratio=1, overflow="fold")
    if has_state:
        grid.add_column(justify="right", no_wrap=True)
    for item in section.items:
        label = Text(item.label)
        if item.note:
            label.append(f"  {item.note}", style="muted")
        row: list[Text] = [Text(item.key), label]
        if has_state:
            row.append(
                Text(item.state, style=state_style(item.state) or "val")
                if item.state is not None
                else Text("")
            )
        grid.add_row(*row)
    return Panel(
        grid,
        title=Text(section.title, style="bold") if section.title else None,
        title_align="left",
        border_style=border_style,
        padding=(0, 1),
    )


def _column_count(max_columns: int) -> int:
    width = console.width
    wanted = 3 if width >= 140 else 2 if width >= 96 else 1
    return max(1, min(wanted, max_columns))


def _split_columns(sections: list[Section], count: int) -> list[list[Section]]:
    """Chia các khối thành `count` cột liên tiếp sao cho cột cao nhất thấp nhất."""
    count = min(count, len(sections))
    if count <= 1:
        return [list(sections)]
    heights = [len(section.items) + 2 for section in sections]
    best: tuple[int, list[list[Section]]] | None = None
    for cuts in combinations(range(1, len(sections)), count - 1):
        bounds = (0, *cuts, len(sections))
        spans = list(zip(bounds, bounds[1:]))
        tallest = max(sum(heights[a:b]) for a, b in spans)
        if best is None or tallest < best[0]:
            best = (tallest, [sections[a:b] for a, b in spans])
    assert best is not None
    return best[1]


def sections_layout(sections: list[Section], max_columns: int = 2) -> Table:
    """Xếp các khối thành 1-3 cột đều nhau, tự đổi theo độ rộng terminal."""
    columns = _split_columns(sections, _column_count(max_columns))
    grid = Table.grid(expand=True, padding=(0, 1))
    for _ in columns:
        grid.add_column(ratio=1)
    grid.add_row(*[Group(*[section_panel(s) for s in column]) for column in columns])
    return grid


def notes_panel(lines: Sequence[str], title: str | None = "Ghi chú") -> Panel:
    return Panel(
        Text("\n".join(lines), style="muted"),
        title=Text(title, style="muted") if title else None,
        title_align="left",
        border_style="dim",
        padding=(0, 1),
    )


def footer(back: str = "Quay lại menu chính", quit_word: str = "quay lại") -> None:
    console.print(
        Panel(
            Text.assemble(("0", "key"), (f"  {MID_DOT}  ", "muted"), (back, "bold")),
            border_style="dim",
            padding=(0, 1),
        )
    )
    console.print(Text(f"Phím tắt: nhập số mục {MID_DOT} q cũng {quit_word}", style="muted"))


def render_menu(
    title: str,
    sections: Sequence[Section],
    *,
    status: Sequence[tuple[str, str]] | None = None,
    notes: Sequence[str] | None = None,
    hero: bool = False,
    env: str | None = None,
    state: str = "Sẵn sàng",
    back: str = "Quay lại menu chính",
    quit_word: str = "quay lại",
    max_columns: int | None = None,
) -> None:
    """Vẽ một màn hình menu hoàn chỉnh: đầu trang, các khối chọn, ghi chú, chân trang.

    hero=True dùng banner có logo (menu chính); mặc định là đầu trang gọn cho menu phụ.
    """
    visible = [s for s in sections if s.items]
    if hero:
        console.print(hero_panel(title, state=state, env=env, status=status))
    else:
        compact_header(title, status)
    if visible:
        console.print(
            sections_layout(visible, max_columns or (3 if hero else 2))
        )
    if notes:
        console.print(notes_panel(notes))
    footer(back, quit_word)


# ------------------------------------------------------------------ màn hình hành động
def heading(text: str, *, gap: bool = True) -> None:
    """Tiêu đề của một màn hình chức năng (thay cho '== Tên ==')."""
    console.print(
        Rule(
            Text.assemble((f"{STAR} ", "star"), (text, "bold")),
            style="bright_blue",
            align="left",
        )
    )
    if gap:
        console.print()


def kv_panel(
    title: str,
    rows: Sequence[tuple[str, object]],
    *,
    border_style: str = "blue",
) -> Panel:
    """Bảng 'nhãn  giá trị' có khung."""
    grid = Table.grid(expand=True, padding=(0, 2))
    grid.add_column(style="label", no_wrap=True)
    grid.add_column(ratio=1, overflow="fold")
    for label, value in rows:
        grid.add_row(Text(str(label)), Text(str(value), style=state_style(value)))
    return Panel(
        grid,
        title=Text(title, style="bold"),
        title_align="left",
        border_style=border_style,
        padding=(0, 1),
    )


def checklist(
    title: str,
    rows: Sequence[tuple[bool, str, str]],
    *,
    border_style: str = "blue",
) -> Panel:
    """Danh sách kiểm tra ✔/✘. rows: (đạt?, nội dung, gợi ý sửa khi không đạt)."""
    grid = Table.grid(expand=True, padding=(0, 1))
    grid.add_column(no_wrap=True)
    grid.add_column(ratio=1)
    for passed, text, fix in rows:
        line = Text(text)
        if not passed and fix:
            line.append(f"  {ARROW} {fix}", style="warn")
        grid.add_row(
            Text(MARK_OK, style="ok") if passed else Text(MARK_BAD, style="err"),
            line,
        )
    return Panel(
        grid,
        title=Text(title, style="bold"),
        title_align="left",
        border_style=border_style,
        padding=(0, 1),
    )


def stack(*blocks: RenderableType) -> RenderableType:
    """Xếp các khối theo chiều dọc (để đặt chung một ô của side_by_side)."""
    return Group(*blocks)


def side_by_side(*blocks: RenderableType, min_width: int = 96) -> RenderableType:
    """Đặt các khối cạnh nhau khi terminal đủ rộng, ngược lại xếp dọc."""
    if len(blocks) < 2 or console.width < min_width:
        return Group(*blocks)
    grid = Table.grid(expand=True, padding=(0, 1))
    for _ in blocks:
        grid.add_column(ratio=1)
    grid.add_row(*blocks)
    return grid


def divider(text: str = "", style: str = "muted") -> None:
    """Đường kẻ ngang có chữ ở giữa, dùng đánh dấu đầu/cuối khối văn bản cần sao chép."""
    console.print(Rule(Text(text, style="bold"), style=style))


def steps(items: Sequence[str], start: int = 1) -> None:
    """Danh sách bước đánh số, thụt lề 2 ký tự."""
    grid = Table.grid(padding=(0, 1))
    grid.add_column(justify="right", no_wrap=True, style="key")
    grid.add_column()
    for number, step in enumerate(items, start):
        grid.add_row(Text(f"{number}."), Text(step))
    console.print(Padding(grid, (0, 0, 0, 2)))


# ------------------------------------------------------------------ thông báo
def say(text: str = "", style: str = "", indent: int = 2) -> None:
    console.print(Text(" " * indent + text, style=style))


def hint(text: str, indent: int = 2) -> None:
    say(text, "muted", indent)


def _message(mark: str, mark_style: str, title: str, detail: str, lead: bool) -> None:
    if lead:
        console.print()
    line = Text("  ")
    line.append(f"{mark} " if mark else "", style=mark_style)
    line.append(title, style=mark_style)
    if detail:
        line.append(f" {detail}")
    console.print(line)


def error(title: str, detail: str = "", *, lead: bool = False) -> None:
    """Dòng lỗi: phần `title` in đỏ, `detail` (hướng dẫn xử lý) in thường."""
    _message("[LỖI]", "err", title, detail, lead)


def warn(title: str, detail: str = "", *, lead: bool = False) -> None:
    _message("[CẢNH BÁO]", "warn", title, detail, lead)


def ok(title: str, detail: str = "", *, lead: bool = False) -> None:
    _message(MARK_OK, "ok", title, detail, lead)


def command(cmd: str) -> None:
    """Dòng 'Lệnh: ...' mờ, kẹp giữa hai dòng trống."""
    console.print()
    console.print(Text(f"Lệnh: {cmd}", style="muted"))
    console.print()


# ------------------------------------------------------------------ nhập liệu
def _clean(value: str) -> str:
    value = "".join(
        character
        for character in value
        if not (
            0xD800 <= ord(character) <= 0xDFFF
            and not 0xDC80 <= ord(character) <= 0xDCFF
        )
    )
    value = value.encode("utf-8", "surrogateescape").decode("utf-8", "ignore")
    return unicodedata.normalize("NFC", value)


def ask(prompt: str = "") -> str:
    """Hỏi một dòng. Ctrl+C / Ctrl+D trả về chuỗi rỗng thay vì ném lỗi.

    `prompt` được truyền thẳng cho input() để readline biết độ dài prompt:
    Backspace/xoá dòng chỉ xoá phần đã gõ, không xoá nhầm prompt.
    """
    try:
        return _clean(input(prompt)).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


def yes(prompt: str, default: bool = False) -> bool:
    """Câu hỏi có/không. Enter = `default`."""
    answer = ask(f"  {prompt} [{'Y/n' if default else 'y/N'}] ").lower()
    if not answer:
        return default
    return answer in {"y", "yes", "c", "co"}


def choice(hint_text: str = "") -> str:
    """Ô nhập lựa chọn ở cuối mỗi menu; trả về chữ thường."""
    suffix = f" [{hint_text}]" if hint_text else ""
    return ask(f"  Nhập lựa chọn của bạn{suffix} : ").lower()


def choose(title: str, options: dict[str, tuple[str, object]]) -> object | None:
    """Hộp chọn nhanh. options: {'1': ('nhãn', giá_trị)}. Trả về giá trị hoặc None nếu bỏ qua."""
    grid = Table.grid(padding=(0, 1))
    grid.add_column(justify="right", no_wrap=True, style="key")
    grid.add_column()
    for key, (label, _) in options.items():
        grid.add_row(Text(key), Text(label))
    console.print()
    console.print(
        Panel(
            grid,
            title=Text(title, style="bold"),
            title_align="left",
            border_style="blue",
            padding=(0, 1),
            expand=False,
        )
    )
    picked = ask("  Chọn: ")
    return options[picked][1] if picked in options else None


def run_action(
    action: Callable[[], object],
    after: Callable[[], object] | None = None,
    *,
    pause_on_success: bool = True,
) -> None:
    """Chạy một chức năng: lỗi bất ngờ được báo gọn, `after` thường là chờ Enter.

    `pause_on_success=False` dành cho mục mở menu con: thoát bình thường (None/0)
    thì về menu chính ngay, chỉ dừng lại khi có lỗi.
    """
    try:
        result = action()
    except KeyboardInterrupt:
        if after is not None:
            after()
        raise
    except Exception as exc:  # noqa: BLE001
        error(f"Chức năng gặp lỗi: {type(exc).__name__}: {exc}", lead=True)
        if after is not None:
            after()
        return
    if after is not None and (pause_on_success or result not in (None, 0)):
        after()


# ------------------------------------------------------------------ tương thích cũ
def draw_legacy(title: str, entries: Sequence[str]) -> None:
    """Vẽ theo định dạng entries cũ của draw_menu: 'phím|nhãn', 'SEP', 'MID', 'INFO:', 'CTR:'.

    Giữ lại để mã bên ngoài còn gọi menu.draw_menu() vẫn chạy; mã mới nên dùng render_menu().
    """
    sections: list[Section] = []
    status: list[tuple[str, str]] = []
    notes: list[str] = []
    back = "Quay lại menu chính"
    current = Section(None)

    def flush() -> None:
        nonlocal current
        if current.items:
            sections.append(current)
        current = Section(None)

    for entry in entries:
        if entry in ("SEP", "MID"):
            flush()
        elif entry.startswith("INFO:"):
            for part in entry[5:].split(" | "):
                label, sep, value = part.partition(": ")
                if sep and label.strip():
                    status.append((label.strip(), value.strip()))
                elif part.strip():
                    notes.append(part.strip())
        elif entry.startswith("CTR:"):
            flush()
            current = Section(entry[4:].strip("─ ") or None)
        else:
            key, _, label = entry.partition("|")
            if key == "0":
                back = label
            else:
                current.items.append(Item(key, label))
    flush()
    render_menu(title, sections, status=status, notes=notes, back=back)
