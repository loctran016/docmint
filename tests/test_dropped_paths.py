import builtins
import io
import sys
import unicodedata
from pathlib import Path

import pytest
from rich.console import Console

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


def test_to_wsl_path_converts_windows_relative_separators():
    assert common.to_wsl_path(r"workspace\de_thi") == Path("workspace/de_thi")


def test_parse_mixed_windows_and_posix_paths_keeps_each_path_separate():
    raw = r"C:\Users\a b\x.pdf /home/loc/y.pdf"

    assert common.parse_dropped_paths(raw) == [
        _expected_windows_path(r"C:\Users\a b\x.pdf"),
        Path("/home/loc/y.pdf"),
    ]


def test_parse_absolute_valid_then_relative_missing_path(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    absolute = tmp_path / "absolute valid.pdf"
    absolute.touch()

    assert common.parse_dropped_paths(f"{absolute} relative-missing.pdf") == [
        absolute,
        Path("relative-missing.pdf"),
    ]


def test_parse_absolute_valid_then_home_relative_missing_path(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    absolute = tmp_path / "absolute valid.pdf"
    absolute.touch()

    assert common.parse_dropped_paths(f"{absolute} ~/missing.pdf") == [
        absolute,
        Path.home() / "missing.pdf",
    ]


def test_parse_absolute_existing_folder_then_relative_missing_path(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    folder = tmp_path / "absolute existing folder"
    folder.mkdir()

    assert common.parse_dropped_paths(f"{folder} relative-missing.pdf") == [
        folder,
        Path("relative-missing.pdf"),
    ]


def test_parse_relative_shell_escaped_space(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    source = tmp_path / "relative folder" / "input file.pdf"
    source.parent.mkdir()
    source.touch()

    assert common.parse_dropped_paths(r"relative\ folder/input\ file.pdf") == [source]


def test_parse_preserves_existing_absolute_unquoted_path_with_spaces(tmp_path):
    source = tmp_path / "absolute folder" / "valid exam.pdf"
    source.parent.mkdir()
    source.touch()

    assert common.parse_dropped_paths(str(source)) == [source]


def test_parse_preserves_existing_absolute_folder_with_spaces(tmp_path):
    folder = tmp_path / "absolute folder with spaces"
    folder.mkdir()

    assert common.parse_dropped_paths(str(folder)) == [folder]


def test_parse_keeps_original_order_for_mixed_quoted_and_unquoted_paths(tmp_path):
    first = tmp_path / "first path.pdf"
    second = tmp_path / "second.pdf"
    third = tmp_path / "third path.pdf"
    for path in (first, second, third):
        path.write_text("pdf", encoding="utf-8")

    raw = f'"{first}" {second} "{third}"'

    assert common.parse_dropped_paths(raw) == [first, second, third]


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("file://wsl.localhost/Ubuntu/home/loc/a%20b.pdf", Path("/home/loc/a b.pdf")),
        ("file://localhost/home/loc/a%20b.pdf", Path("/home/loc/a b.pdf")),
    ],
)
def test_file_uri_host_forms(uri, expected):
    assert common.to_wsl_path(uri) == expected


def test_parse_uses_existing_whole_relative_or_absolute_path_before_splitting(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    relative_folder = root / "New Folder"
    relative_folder.mkdir(parents=True)
    absolute_file = tmp_path / "absolute folder" / "exam.pdf"
    absolute_file.parent.mkdir()
    absolute_file.write_text("pdf", encoding="utf-8")
    monkeypatch.setattr(common, "ROOT_DIR", root)

    assert common.parse_dropped_paths("New Folder") == [relative_folder.resolve()]
    assert common.parse_dropped_paths(str(absolute_file)) == [absolute_file.resolve()]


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
    assert all(Path(path).is_absolute() for path, _ in rejected)


def test_prompt_dropped_paths_valid_file_and_rejected_extension(monkeypatch, tmp_path):
    pdf = tmp_path / "a.pdf"
    txt = tmp_path / "b.txt"
    pdf.write_text("pdf", encoding="utf-8")
    txt.write_text("txt", encoding="utf-8")
    answers = iter([f'"{pdf}" "{txt}"', ""])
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


def test_prompt_accumulates_paths_until_enter_and_deduplicates(monkeypatch, tmp_path):
    first = tmp_path / "a one.pdf"
    second = tmp_path / "b.pdf"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")
    answers = iter([f'"{first}"', f'"{second}" "{first}"', ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))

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
    answers = iter([str(pdf), "", str(folder), "", str(bad_file), "", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))

    single = common.prompt_dropped_paths("File", "file", [".pdf"], False, tmp_path)
    directory = common.prompt_dropped_paths("Thư mục", "dir", None, False, tmp_path)
    invalid = common.prompt_dropped_paths("Sai đuôi", "file", [".pdf"], False, tmp_path)
    default = common.prompt_dropped_paths("Mặc định", "dir", None, False, tmp_path)

    assert single == [pdf]
    assert directory == [folder]
    assert invalid == []
    assert default is None


def test_prompt_mixed_valid_invalid_drops_invalid_without_confirmation(monkeypatch, tmp_path):
    pdf = tmp_path / "a [1].pdf"
    pdf.write_text("pdf", encoding="utf-8")
    answers = iter([f'"{pdf}" {tmp_path / "missing.pdf"}', ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))

    result = common.prompt_dropped_paths("Chọn PDF", "file", ["pdf"], True, tmp_path)

    assert result == [pdf]


def test_prompt_mixed_absolute_valid_and_relative_missing_auto_drops(monkeypatch, tmp_path):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    pdf = tmp_path / "absolute valid.pdf"
    pdf.touch()
    answers = iter([f"{pdf} relative-missing.pdf", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))

    result = common.prompt_dropped_paths("Chọn PDF", "file", ["pdf"], True, tmp_path)

    assert result == [pdf]


def test_prompt_keeps_valid_folder_and_drops_relative_missing_file(monkeypatch, tmp_path):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    folder = tmp_path / "absolute existing folder"
    folder.mkdir()
    answers = iter([f"{folder} relative-missing.pdf", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))

    result = common.prompt_dropped_paths("Chọn đề", "any", ["pdf"], True, tmp_path)

    assert result == [folder]


def test_prompt_all_invalid_returns_empty_after_enter(monkeypatch, tmp_path):
    answers = iter([str(tmp_path / "missing.pdf"), ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))

    assert common.prompt_dropped_paths("Chọn PDF", "file", ["pdf"], True, tmp_path) == []


def test_prompt_prints_absolute_path_for_rejected_relative_input(monkeypatch, tmp_path):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    answers = iter([r"missing\a.pdf", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))
    from src.core import ui

    with ui.console.capture() as capture:
        result = common.prompt_dropped_paths("Chọn PDF", "file", ["pdf"], True, tmp_path)

    assert result == []
    output = capture.get()
    assert "✘ " in output
    assert str(tmp_path / "missing" / "a.pdf") in output
    assert "(File not founded)" in output


def test_path_result_keeps_long_path_unwrapped_at_narrow_console(monkeypatch):
    from src.core import ui

    narrow_console = Console(width=12, theme=ui.THEME, highlight=False)
    monkeypatch.setattr(ui, "console", narrow_console)
    long_path = "/tmp/a folder with a long name/[question].pdf"

    with narrow_console.capture() as capture:
        ui.path_result(long_path, valid=False, detail="File not founded")

    output = capture.get()
    assert f"✘ {long_path}  (File not founded)" in output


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
        io.StringIO(f'2\n"{dropped_dir}"\n\n\n0\n'),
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
        io.StringIO(f'1\n"{dropped_file}"\n\ny\n\n0\n'),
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


def test_resolve_inputs_resolves_relative_paths_from_root_and_deduplicates(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "New Folder").mkdir(parents=True)
    monkeypatch.setattr(common, "ROOT_DIR", root)
    monkeypatch.chdir(tmp_path)

    paths, is_default = common.resolve_inputs(
        "cli_input", root, [r"New Folder\de_thi", "New Folder/de_thi"]
    )

    assert paths == [(root / "New Folder" / "de_thi").resolve()]
    assert is_default is False


def test_resolve_dir_converts_windows_relative_path_without_backslash_name(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)

    path, is_default = common.resolve_dir("output", tmp_path, r"output\ket_qua")

    assert path == (tmp_path / "output" / "ket_qua").resolve()
    assert is_default is False
