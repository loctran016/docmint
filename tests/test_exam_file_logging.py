import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import re
from pathlib import Path

from src.core import common
from src.llm import exam_solver
from src.llm import exam_logging
from src.llm.exam_logging import (
    ExamFileLogger,
    activate_logger,
    log_cache_event,
    log_print,
    restore_logger,
)


def test_file_keys_distinguish_same_name_and_relative_folder(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    monkeypatch.setattr(common, "ROOT_DIR", repo)
    first = tmp_path / "one" / "de1" / "cau:1.pdf"
    second = tmp_path / "two" / "de1" / "cau:1.pdf"

    first_key = common.make_file_key(first)
    second_key = common.make_file_key(second)

    first_hash = hashlib.sha256(str(first.resolve()).encode()).hexdigest()[:8]
    second_hash = hashlib.sha256(str(second.resolve()).encode()).hexdigest()[:8]
    assert first_key.endswith(f"__{first_hash}")
    assert second_key.endswith(f"__{second_hash}")
    assert first_key != second_key
    assert "/" not in first_key and "\\" not in first_key and ":" not in first_key
    assert len(common.make_file_key(tmp_path / ("x" * 300 + ".pdf"))) <= 180


def test_file_cache_is_scoped_by_key_and_content_hash(tmp_path, monkeypatch):
    cache_root = tmp_path / "cache"
    source = tmp_path / "de1" / "cau1.pdf"
    source.parent.mkdir()
    source.write_bytes(b"version one")
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(exam_solver, "DEFAULT_CACHE_DIR", cache_root)

    file_key, first_hash, first_dir = exam_solver._prepare_file_cache(source)
    cache_path = exam_solver._resolve_cache_path(
        file_key, "step4_batches", first_hash
    )
    exam_solver._atomic_json_write(
        cache_path, {"source_hash": first_hash, "batches": {"old": {}}}
    )

    source.write_bytes(b"version two")
    new_key, second_hash, second_dir = exam_solver._prepare_file_cache(source)

    assert new_key == file_key
    assert second_hash != first_hash
    assert first_dir != second_dir
    assert exam_solver._load_json(cache_path, second_hash) == {}
    assert exam_solver._resolve_cache_path(
        new_key, "step4_batches", second_hash
    ) != cache_path


def test_exam_logger_flushes_live_and_appends_separate_runs(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    source = repo / "workspace" / "de-thi" / "de1" / "cau1.pdf"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"pdf")
    monkeypatch.setattr(common, "ROOT_DIR", repo)

    logger = ExamFileLogger(source)
    token = activate_logger(logger)
    try:
        log_print("Đang giải câu 1/2", flush=True)
        assert "Đang giải câu 1/2" in logger.log_path.read_text(encoding="utf-8")
        logger.finish(True)
    finally:
        restore_logger(token)
    output = capsys.readouterr().out

    assert "===== de1/cau1.pdf =====" in output
    assert "Tổng kết: thành công" in output
    assert str(logger.log_path) in output
    assert f"| {source.resolve()} =====" in logger.log_path.read_text(encoding="utf-8")

    second = ExamFileLogger(source)
    second.write("Lần chạy kế tiếp\n")
    second.finish(False)
    saved = logger.log_path.read_text(encoding="utf-8")
    assert len(re.findall(r"===== RUN ", saved)) == 2
    assert "Lần chạy kế tiếp" in saved
    assert saved.count("Tổng kết:") == 2


def test_status_is_truncated_by_terminal_display_width(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    source = repo / "workspace" / "Dinh dưỡng" / "Y22-70.pdf"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"pdf")
    monkeypatch.setattr(common, "ROOT_DIR", repo)
    monkeypatch.setattr(
        exam_logging.shutil,
        "get_terminal_size",
        lambda fallback: os.terminal_size((40, 20)),
    )

    logger = ExamFileLogger(source)
    logger.status("3/49 e\u0301漢 mô tả rất dài")
    logger.finish(True)

    output = capsys.readouterr().out
    status_line = next(line for line in output.splitlines() if "3/49" in line)
    assert status_line.startswith("[Dinh dưỡng/Y22-70.pdf] 3/49 e\u0301漢")
    assert status_line.endswith("…")
    assert exam_logging._terminal_width("e\u0301漢") == 3
    assert exam_logging._terminal_width(status_line) <= 39


def test_non_tty_statuses_use_distinct_lines_and_skip_duplicates(
    tmp_path, monkeypatch, capsys
):
    repo = tmp_path / "repo"
    source = repo / "workspace" / "de1" / "cau1.pdf"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"pdf")
    monkeypatch.setattr(common, "ROOT_DIR", repo)

    logger = ExamFileLogger(source)
    logger.status("đang đọc")
    logger.status("đang đọc")
    logger.status("đã xong")
    logger.finish(True)

    output = capsys.readouterr().out
    assert "\r" not in output
    assert output.count("[de1/cau1.pdf] đang đọc") == 1
    assert output.count("[de1/cau1.pdf] đã xong") == 1


def test_short_status_keeps_full_detail_in_exam_log(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    source = repo / "workspace" / "de1" / "cau1.pdf"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"pdf")
    monkeypatch.setattr(common, "ROOT_DIR", repo)

    logger = ExamFileLogger(source)
    token = activate_logger(logger)
    try:
        exam_solver._print_status("Chi tiết đầy đủ để ghi log", "Trạng thái ngắn")
        logger.finish(True)
    finally:
        restore_logger(token)

    output = capsys.readouterr().out
    saved = logger.log_path.read_text(encoding="utf-8")
    assert "[de1/cau1.pdf] Trạng thái ngắn" in output
    assert "Chi tiết đầy đủ để ghi log" in saved
    assert "Trạng thái ngắn" not in saved


def test_cache_events_are_written_to_the_exam_log(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    source = repo / "workspace" / "de-thi" / "exam.pdf"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"pdf")
    monkeypatch.setattr(common, "ROOT_DIR", repo)

    logger = ExamFileLogger(source)
    token = activate_logger(logger)
    try:
        log_cache_event("MISS | key=abc | file=/cache/review.json | lý do: không có file")
        logger.finish(False)
    finally:
        restore_logger(token)

    assert "MISS | key=abc | file=/cache/review.json | lý do: không có file" in (
        logger.log_path.read_text(encoding="utf-8")
    )


def test_concurrent_cache_writes_keep_each_batch(tmp_path):
    cache_path = tmp_path / "key" / "content" / "key_step4_batches.json"

    def write(batch_id):
        exam_solver._atomic_json_write(
            cache_path,
            {"source_hash": "content", "batches": {batch_id: {"ok": True}}},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(write, ("first", "second")))

    assert set(exam_solver._load_json(cache_path)["batches"]) == {"first", "second"}


def test_parallel_pipeline_keeps_same_named_source_logs_separate(
    tmp_path, monkeypatch, capsys
):
    repo = tmp_path / "repo"
    monkeypatch.setattr(common, "ROOT_DIR", repo)
    monkeypatch.setattr(exam_solver, "DEFAULT_CACHE_DIR", repo / ".cache" / "exam")
    sources = [
        repo / "workspace" / "de-thi" / folder / filename
        for folder, filename in (
            ("de1", "cau1.pdf"),
            ("de2", "cau1.pdf"),
            ("de3", "cau2.pdf"),
        )
    ]
    for path in sources:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(path.parent.name.encode())
    jobs = [
        exam_solver.ExamJob(path, repo / "output", "test", "Test", "off", [])
        for path in sources
    ]

    async def stage_notebook(*args):
        return exam_solver.NotebookResult([], {}, {})

    async def stage_solve(job, *args):
        await asyncio.sleep(0.01)
        exam_solver.print(f"MARKER {job.pdf_path.parent.name}")

    monkeypatch.setattr(common, "read_notebook_id", lambda: "notebook")
    monkeypatch.setattr(exam_solver, "_stage_notebook", stage_notebook)
    monkeypatch.setattr(exam_solver, "_stage_solve", stage_solve)
    monkeypatch.setenv("DEEPSEEK_giai_de", "false")

    failures, stop = asyncio.run(
        exam_solver.run_pipeline(
            jobs, force=False, web_model="", web_gem="", backend="auto"
        )
    )
    output = capsys.readouterr().out
    logs = list((repo / "logs").glob("*.log"))

    assert not failures and not stop
    assert len(logs) == 3
    assert len({path.name for path in logs}) == 3
    for folder, filename in (("de1", "cau1.pdf"), ("de2", "cau1.pdf"), ("de3", "cau2.pdf")):
        header = f"===== {folder}/{filename} ====="
        assert output.count(header) == 1
        block = output.split(header, 1)[1].split("Tổng kết:", 1)[0]
        assert f"MARKER {folder}" in block
        for other in {"de1", "de2", "de3"} - {folder}:
            assert f"MARKER {other}" not in block
