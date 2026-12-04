import sys

import menu


def _show_menu(monkeypatch, *, full=False, choices=("0",)):
    rendered = []
    choice_iter = iter(choices)
    monkeypatch.setattr(menu, "clear", lambda: None)
    monkeypatch.setattr(menu, "draw_menu", lambda _title, items: rendered.extend(items))
    monkeypatch.setattr(menu, "ask", lambda _prompt: next(choice_iter))
    monkeypatch.setattr(menu.common, "get_notebook_name", lambda: "notebook")
    monkeypatch.setattr(
        sys,
        "argv",
        ["menu.py"] + (["--full"] if full else []),
    )
    menu.main_menu()
    return rendered


def test_main_menu_hides_developing_and_renumbers_regular_items(monkeypatch):
    items = _show_menu(monkeypatch)

    assert "13|Giải đề y khoa — 5 bước (NotebookLM + LLM)" in items
    assert "14|Promt chatGPT chỉnh văn phong" in items
    assert "20|Sửa thư mục Input/Output" in items
    assert not any("Developing" in item for item in items)
    assert not any(item.startswith(("21|", "22|")) for item in items)


def test_main_menu_full_moves_developing_items_to_highest_numbers(monkeypatch):
    items = _show_menu(monkeypatch, full=True)
    developing_index = items.index("CTR:── Developing ──")

    assert items[developing_index : developing_index + 3] == [
        "CTR:── Developing ──",
        "21|Biên tập văn phong (lớp viết lại bài giảng)",
        "22|Tạo bộ câu hỏi theo chủ đề",
    ]


def test_prompt_menu_item_runs_prompt_script(monkeypatch):
    calls = []
    monkeypatch.setattr(menu, "exec_uv", lambda *args, **kwargs: calls.append(args))
    monkeypatch.setattr(menu.common, "wait_for_menu", lambda: None)
    _show_menu(
        monkeypatch,
        choices=("14", "0"),
    )

    assert calls == [("src/ingest/prompt_van_phong.py",)]
