import json

from src.ingest.process_book import (
    TocEntry,
    clean_output,
    main,
    merge_book,
    normalize_headings,
    parse_batch,
    parse_toc,
    sanitize_text,
)
from src.core.quality_check import analyze, format_report


def test_sanitize_text_removes_repeated_bare_section_markers():
    assert sanitize_text("Da § là § cơ § quan § lớn § nhất.") == "Da là cơ quan lớn nhất."
    assert sanitize_text("# § ĐẠI § CƯƠNG § VỀ § CẤU § TẠO") == "# ĐẠI CƯƠNG VỀ CẤU TẠO"
    assert sanitize_text("Điều § 5 quy định") == "Điều § 5 quy định"
    assert sanitize_text("  [§] Da [ §] là [§ ] cơ quan") == "  Da là cơ quan"


def test_sanitize_text_removes_numeric_math_and_ocr_formatting():
    assert sanitize_text("độ dày $0,4-1,5$ mm") == "độ dày 0,4-1,5 mm"
    assert sanitize_text("$x^2$") == "$x^2$"
    assert sanitize_text("Nội\u00a0tiết\u200b") == "Nội tiết"


def test_sanitize_text_is_idempotent():
    once = sanitize_text("  Da § là § cơ quan  .\n\n\n\n# § ĐẠI § CƯƠNG")
    assert sanitize_text(once) == once


def test_batch_page_tags_survive_until_batch_parser():
    raw = clean_output(
        "<<<PAGE_00001>>>\nDa § là § cơ quan.",
        preserve_page_tags=True,
    )
    assert parse_batch(raw, [1]) == {1: "Da là cơ quan."}


def test_offline_quality_report_counts_remaining_section_marks_by_page():
    result = analyze({1: "§ 5", 2: "A § B § C"}, spell=False)
    assert result["section"] == {"1": 1, "2": 2}
    assert any("Còn sót ký tự §: 3 ký tự trên 2 trang" in line for line in format_report(result))


def test_parse_toc_leaders_roman_pages_and_split_rows():
    toc = parse_toc({
        1: "# MỤC LỤC\n1. ĐẠI CƯƠNG ........ i\n1.1. Dịch tễ\n học ........ ii\n"
    })
    assert toc == [
        TocEntry("1. ĐẠI CƯƠNG", 2, 1),
        TocEntry("1.1. Dịch tễ học", 3, 2),
    ]


def test_merge_book_writes_detected_toc_and_excludes_its_headings(tmp_path):
    work = tmp_path / ".pages" / "Book"
    work.mkdir(parents=True)
    (work / "p00001.md").write_text(
        "# MỤC LỤC\n1. ĐẠI CƯƠNG ........ 1\nNội dung mục lục.\n", encoding="utf-8"
    )
    (work / "p00002.md").write_text(
        "# 1. ĐẠI CƯƠNG\nNội dung chương.\nMột dòng nữa.\n", encoding="utf-8"
    )

    merged = merge_book("Book", work, 2, tmp_path, False, False)
    result = merged["outputs"][0].read_text(encoding="utf-8")
    assert "<!-- toc:start -->" in result and "<!-- toc:end -->" in result
    assert "## 1. ĐẠI CƯƠNG" in result
    assert (work / "toc.auto.txt").read_text(encoding="utf-8") == "2\t1. ĐẠI CƯƠNG\t1\n"


def test_normalize_headings_matches_ocr_without_diacritics_and_applies_levels():
    body = "# 1. DAI CUONG\n\n## 2.2. Màng đáy"
    result, _ = normalize_headings(
        body,
        [TocEntry("1. ĐẠI CƯƠNG", 1, 1), TocEntry("2.2. Màng đáy", 3, 2)],
    )
    assert result == "# 1. DAI CUONG\n\n### 2.2. Màng đáy"


def test_normalize_headings_demotes_unmatched_h1_and_keeps_fallback_without_toc():
    result, _ = normalize_headings("# Chương ngoài mục lục", [TocEntry("Chương 1", 1, 1)])
    assert result == "## Chương ngoài mục lục"
    fallback, _ = normalize_headings(
        "# 7. YẾU TỐ ẢNH HƯỞNG TỔNG HỢP HẮC TỐ\n## 2.2. Màng đáy", []
    )
    assert fallback == "## 7. YẾU TỐ ẢNH HƯỞNG TỔNG HỢP HẮC TỐ\n### 2.2. Màng đáy"


def test_normalize_headings_moves_author_and_is_idempotent():
    body = "# CẤU TRÚC VÀ CHỨC NĂNG CỦA LÔNG TÓC MÓNG BS.CKI. Lê Minh Phương"
    expected = "# CẤU TRÚC VÀ CHỨC NĂNG CỦA LÔNG TÓC MÓNG\nLê Minh Phương"
    once, _ = normalize_headings(body, [])
    twice, _ = normalize_headings(once, [])
    assert once == expected
    assert twice == expected


def test_fix_existing_dry_run_does_not_write_files(tmp_path, monkeypatch):
    work = tmp_path / ".pages" / "Book"
    work.mkdir(parents=True)
    (work / "meta.json").write_text(json.dumps({"pages": 1}), encoding="utf-8")
    page = work / "p00001.md"
    page.write_text("Da § là § cơ quan.", encoding="utf-8")
    monkeypatch.setattr("sys.argv", [
        "process_book.py", "--fix-existing", "--dry-run", "--no-quality", "--out", str(tmp_path),
    ])

    assert main() == 0
    assert page.read_text(encoding="utf-8") == "Da § là § cơ quan."
    assert not (work / "_backup_before_fix").exists()
    assert not (tmp_path / "Book.md").exists()


def test_fix_existing_runs_without_pdf_or_api_key_and_backs_up_pages(tmp_path, monkeypatch):
    work = tmp_path / ".pages" / "Book"
    work.mkdir(parents=True)
    (work / "meta.json").write_text(json.dumps({"pages": 1}), encoding="utf-8")
    page = work / "p00001.md"
    page.write_text("# Da § là § cơ quan.", encoding="utf-8")
    monkeypatch.setattr("sys.argv", [
        "process_book.py", "--fix-existing", "--no-quality", "--out", str(tmp_path),
    ])
    for key in ("GEMINI_API_KEYS", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    assert main() == 0
    assert page.read_text(encoding="utf-8") == "# Da là cơ quan."
    assert (work / "_backup_before_fix" / "p00001.md").read_text(encoding="utf-8") == (
        "# Da § là § cơ quan."
    )
    assert (tmp_path / "Book.md").read_text(encoding="utf-8").startswith("# Da là cơ quan.")
