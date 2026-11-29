import importlib.util
from pathlib import Path
import subprocess
import sys


SCRIPT = Path(__file__).resolve().parents[1] / "config/benh_an_sv/tools/make_knowledge.py"
SPEC = importlib.util.spec_from_file_location("make_knowledge", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
make_knowledge = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(make_knowledge)


def test_upsert_index_row_keeps_table_shape_and_updates_existing_entry(tmp_path, monkeypatch):
    monkeypatch.setattr(make_knowledge, "ROOT", tmp_path)
    index = tmp_path / "INDEX.md"
    header = ["Triệu chứng / chủ đề", "File", "Nhóm nguyên nhân", "Trạng thái"]
    index.write_text(
        "# INDEX\n\n"
        "| Triệu chứng / chủ đề | File | Nhóm nguyên nhân | Trạng thái |\n"
        "|---|---|---|---|\n"
        "| Đau bụng | dau-bung.md | tiêu hoá | NHAP |\n\n"
        "Ghi chú cuối file.\n",
        encoding="utf-8",
    )

    make_knowledge._upsert_index_row(
        index, header, ["Đau bụng", "dau-bung.md", "tiêu hoá", "DA_RA_SOAT"], 1, "dau-bung.md"
    )

    rows = [make_knowledge.parse_row(line) for line in index.read_text(encoding="utf-8").splitlines()]
    matching_rows = [row for row in rows if row and len(row) == 4 and row[1] == "dau-bung.md"]
    assert matching_rows == [["Đau bụng", "dau-bung.md", "tiêu hoá", "DA_RA_SOAT"]]
    assert "Ghi chú cuối file." in index.read_text(encoding="utf-8")


def test_citation_checker_rejects_unclosed_quote(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("Câu trích bị cắt giữa chừng", encoding="utf-8")
    causes = tmp_path / "CAUSES.md"
    causes.write_text("| TEST | Test | Khác |\n", encoding="utf-8")
    knowledge = tmp_path / "knowledge.md"
    knowledge.write_text(
        "## TEST — Test\n"
        "| ID | Nguồn dữ kiện | Loại | Nội dung | Mục checklist | Sách (nguồn) | Trích nguyên văn |\n"
        "|---|---|---|---|---|---|---|\n"
        "| KN-DB-B01@TEST | BS | G | Nội dung | DB-01 | 1 | “Câu trích bị cắt giữa chừng |\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT.parent / "kiem_tra_kien_thuc.py"),
            str(knowledge),
            "--nguon",
            str(source),
            "--causes",
            str(causes),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert "trích dẫn chưa đóng" in result.stdout
