import builtins
import io
import sys
import unicodedata
from pathlib import Path

import pytest

from src.core import common


def _expected_windows_path(path):
    if common.IS_WIN:
        return Path(path)
    drive, rest = path[0].lower(), path[2:].replace("\\", "/")
    return Path(f"/mnt/{drive}/{rest.lstrip('/')}")


def test_parse_unquoted_windows_path_with_spaces():
    raw = r"C:\Users\Loc\Sách y\a.pdf"

    assert common.parse_dropped_paths(raw) == [_expected_windows_path(raw)]


def test_parse_multiple_quoted_windows_paths():
    raw = r'"C:\Users\Loc\a b.pdf" "C:\Users\Loc\c.pdf"'

    assert common.parse_dropped_paths(raw) == [
        _expected_windows_path(r"C:\Users\Loc\a b.pdf"),
        _expected_windows_path(r"C:\Users\Loc\c.pdf"),
    ]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (r"\\wsl.localhost\Ubuntu\home\loc\x.pdf", Path("/home/loc/x.pdf")),
        (r"\\wsl$\Ubuntu\home\loc\x.pdf", Path("/home/loc/x.pdf")),
        (r"/home/loc/my\ file.pdf", Path("/home/loc/my file.pdf")),
        ("  \n/home/loc/a.pdf\n/home/loc/b.pdf\n  ",
         [Path("/home/loc/a.pdf"), Path("/home/loc/b.pdf")]),
        ("file:///C:/Users/Loc/a%20b.pdf",
         _expected_windows_path(r"C:\Users\Loc\a b.pdf")),
    ],
)
def test_parse_other_dropped_path_forms(raw, expected):
    parsed = common.parse_dropped_paths(raw)
    assert parsed == expected if isinstance(expected, list) else parsed == [expected]


def test_parse_removes_empty_and_duplicate_paths():
    path = r"C:\Users\Loc\a.pdf"
    assert common.parse_dropped_paths(f'  "{path}"  "{path}"  \n') == [
        _expected_windows_path(path)
    ]
    assert common.parse_dropped_paths(" \n\t ") == []


def test_validate_paths_matches_nfc_input_to_nfd_file(tmp_path):
    nfd_name = unicodedata.normalize("NFD", "Đái tháo đường.pdf")
    actual = tmp_path / nfd_name
    actual.write_text("test", encoding="utf-8")
    nfc_input = unicodedata.normalize("NFC", str(tmp_path / "Đái tháo đường.pdf"))

    valid, rejected = common.validate_paths(
        common.parse_dropped_paths(f'"{nfc_input}"'), kind="file", exts=[".pdf"]
    )

    assert valid == [actual]
    assert rejected == []


def test_validate_paths_reports_missing_wrong_kind_and_extension(tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    wrong_extension = tmp_path / "note.txt"
    wrong_extension.write_text("test", encoding="utf-8")

    valid, rejected = common.validate_paths(
        [folder, wrong_extension, tmp_path / "missing.pdf"],
        kind="file",
        exts=[".pdf"],
    )

    assert valid == []
    assert [reason for _, reason in rejected] == [
        "Đường dẫn không phải file",
        "Sai đuôi file (chỉ nhận .pdf)",
        "Đường dẫn không tồn tại",
    ]


def test_prompt_dropped_paths_valid_file_and_rejected_extension(monkeypatch, tmp_path):
    pdf = tmp_path / "a.pdf"
    txt = tmp_path / "b.txt"
    pdf.write_text("pdf", encoding="utf-8")
    txt.write_text("txt", encoding="utf-8")
    answers = iter([f'"{pdf}" "{txt}"', "y"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))

    result = common.prompt_dropped_paths(
        "Chọn PDF", "file", [".pdf"], True, tmp_path
    )

    assert result == [pdf]


def test_prompt_enter_returns_default_marker(monkeypatch, tmp_path):
    monkeypatch.setattr(builtins, "input", lambda prompt="": "")

    assert common.prompt_dropped_paths(
        "Chọn PDF", "file", [".pdf"], False, tmp_path
    ) is None


def test_prompt_accepts_multiple_files(monkeypatch, tmp_path):
    first = tmp_path / "a one.pdf"
    second = tmp_path / "b.pdf"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")
    monkeypatch.setattr(builtins, "input", lambda prompt="": f'"{first}" "{second}"')

    result = common.prompt_dropped_paths(
        "Nhiều file", "file", [".pdf"], True, tmp_path
    )

    assert result == [first, second]


def test_prompt_file_and_directory_cases(monkeypatch, tmp_path):
    pdf = tmp_path / "book.pdf"
    folder = tmp_path / "books"
    bad_file = tmp_path / "bad.txt"
    pdf.write_text("pdf", encoding="utf-8")
    folder.mkdir()
    bad_file.write_text("txt", encoding="utf-8")
    answers = iter([str(pdf), str(folder), str(bad_file), "y", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))

    single = common.prompt_dropped_paths("File", "file", [".pdf"], False, tmp_path)
    directory = common.prompt_dropped_paths("Thư mục", "dir", None, False, tmp_path)
    invalid = common.prompt_dropped_paths("Sai đuôi", "file", [".pdf"], False, tmp_path)
    default = common.prompt_dropped_paths("Mặc định", "dir", None, False, tmp_path)

    assert single == [pdf]
    assert directory == [folder]
    assert invalid == []
    assert default is None


def test_resolve_inputs_reads_pipe_separated_paths(tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(common, "DIR_CONFIG_FILE", config_dir / "dir.txt")
    first = tmp_path / "first folder"
    second = tmp_path / "second"
    common.write_dir_config("test_input", f"{first}|{second}")

    paths, is_default = common.resolve_inputs("test_input", tmp_path, None)

    assert paths == [first, second]
    assert is_default is False


def test_resolve_inputs_preserves_spaces_in_cli_path_arguments(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    first = tmp_path / "folder with space" / "a.pdf"
    second = tmp_path / "folder with space" / "b.pdf"

    paths, is_default = common.resolve_inputs("cli_input", tmp_path, [str(first), str(second)])

    assert paths == [first, second]
    assert is_default is False


def test_process_book_finds_multiple_inputs_once_in_natural_order(tmp_path):
    from src.ingest.process_book import find_pdfs

    folder = tmp_path / "pdfs"
    folder.mkdir()
    first = folder / "book 2.pdf"
    second = folder / "book 10.pdf"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")

    assert find_pdfs([second, folder, first], None) == [first, second]


def test_process_book_positional_input_keeps_zero_one_and_many_compatibility(monkeypatch):
    from src.ingest import process_book

    for argv, expected in [
        (["process_book.py"], []),
        (["process_book.py", "workspace/input_pdfs"], ["workspace/input_pdfs"]),
        (["process_book.py", "a.pdf", "b.pdf"], ["a.pdf", "b.pdf"]),
        (["process_book.py", "workspace/input_pdfs", "--max-runtime", "10"],
         ["workspace/input_pdfs"]),
    ]:
        monkeypatch.setattr(sys, "argv", argv)
        assert process_book.parse_args().input == expected


def test_menu_23_accepts_dropped_input_with_fake_stdin(tmp_path, monkeypatch):
    import menu

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(common, "DIR_CONFIG_FILE", config_dir / "dir.txt")
    monkeypatch.setattr(menu, "clear", lambda: None)
    monkeypatch.setattr(menu, "draw_menu", lambda *args, **kwargs: None)
    monkeypatch.setattr(menu, "pause", lambda: None)
    dropped_dir = tmp_path / "PDF folder"
    dropped_dir.mkdir()
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(f'2\n"{dropped_dir}"\n\n0\n'),
    )

    menu.dir_menu()

    values = common.read_dir_config()
    assert values["process_book_input"] == str(dropped_dir)


def test_menu_23_file_for_directory_uses_parent_after_confirmation(tmp_path, monkeypatch):
    import menu

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(common, "DIR_CONFIG_FILE", config_dir / "dir.txt")
    monkeypatch.setattr(menu, "clear", lambda: None)
    monkeypatch.setattr(menu, "draw_menu", lambda *args, **kwargs: None)
    monkeypatch.setattr(menu, "pause", lambda: None)
    dropped_file = tmp_path / "PDF folder" / "book.pdf"
    dropped_file.parent.mkdir()
    dropped_file.write_text("pdf", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(f'1\n"{dropped_file}"\ny\n\n0\n'),
    )

    menu.dir_menu()

    values = common.read_dir_config()
    assert values["ocr_pdfs_input"] == str(dropped_file.parent)


def test_resolve_inputs_preserves_relative_nfd_path_with_spaces(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    actual = tmp_path / unicodedata.normalize("NFD", "Đái tháo đường.pdf")
    actual.write_text("test", encoding="utf-8")
    nfc_name = unicodedata.normalize("NFC", actual.name)
    paths, is_default = common.resolve_inputs("cli_input", tmp_path, [nfc_name])
    assert paths == [actual]
    assert is_default is False
