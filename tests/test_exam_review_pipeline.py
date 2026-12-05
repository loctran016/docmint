import asyncio
import json
import time
from pathlib import Path
import types

import pytest

from src.core import common
from src.llm import exam_solver
from src.llm import exam_preprocessor
from src.llm.exam_preprocessor import (
    QuestionItem,
    _build_reviewed,
    _review_chunks,
    _validate_review_items,
    mark_duplicate_options,
)


def _question(**kwargs):
    values = {
        "id": "Q59_1",
        "q_num": "59",
        "stem": "Bệnh nhân đau ngực. Câu 60 hỏi biến chứng nào?",
        "options": [
            "A. Theo dõi",
            "B. Dùng thuốc",
            "C. Phẫu thuật",
            "D. Không xử trí",
        ],
    }
    values.update(kwargs)
    return QuestionItem(**values)


def test_preprocessor_tty_prompt_uses_configured_default_on_enter(tmp_path, monkeypatch):
    configured = tmp_path / "configured exams"
    configured.mkdir()
    config_dir = tmp_path / "config"
    monkeypatch.setattr(common, "DIR_CONFIG_FILE", config_dir / "dir.txt")
    common.write_dir_config("giai_de_input", str(configured))
    prompt_calls = []
    monkeypatch.setattr(exam_preprocessor, "_can_prompt_for_input", lambda: True)
    monkeypatch.setattr(
        common,
        "prompt_dropped_paths",
        lambda *args: prompt_calls.append(args) or None,
    )

    assert exam_preprocessor._resolve_preprocessor_inputs(None) == [configured]
    assert str(configured) in prompt_calls[0][-1]


def test_preprocessor_scans_multiple_folders_and_accepts_uppercase_pdf(tmp_path, monkeypatch, capsys):
    empty = tmp_path / "empty"
    no_pdf = tmp_path / "no pdf"
    pdf_dir = tmp_path / "pdfs"
    for folder in (empty, no_pdf, pdf_dir):
        folder.mkdir()
    (no_pdf / "notes.txt").write_text("notes", encoding="utf-8")
    uppercase_pdf = pdf_dir / "exam.PDF"
    uppercase_pdf.touch()
    missing = tmp_path / "missing folder"
    processed = []
    monkeypatch.setattr(exam_preprocessor, "_load_dotenv_best_effort", lambda: None)
    monkeypatch.setattr(
        exam_preprocessor,
        "parse_args",
        lambda: types.SimpleNamespace(
            input_path=[empty, no_pdf, pdf_dir, missing],
            img_out=tmp_path / "images",
            no_ai_review=True,
            force_review=False,
        ),
    )
    monkeypatch.setattr(
        exam_preprocessor,
        "preprocess_pdf",
        lambda path, *args, **kwargs: processed.append(Path(path)) or [],
    )

    exam_preprocessor.main()

    output = capsys.readouterr().out
    assert processed == [uppercase_pdf]
    assert f"Thư mục rỗng: {empty}" in output
    assert f"Thư mục có file nhưng không có PDF được hỗ trợ: {no_pdf}" in output
    assert "File not founded" in output
    assert "Các file tìm thấy trong thư mục" in output
    assert not (tmp_path / "images").exists()


def test_preprocessor_missing_input_stops_before_creating_output(tmp_path, monkeypatch):
    missing = tmp_path / "missing.pdf"
    monkeypatch.setattr(exam_preprocessor, "_can_prompt_for_input", lambda: False)
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)

    with pytest.raises(SystemExit) as exc_info:
        exam_preprocessor._resolve_preprocessor_inputs([missing])

    assert exc_info.value.code == 1
    assert not (tmp_path / "images").exists()


def test_preprocessor_parse_args_preserves_file_uri_with_spaces(tmp_path, monkeypatch):
    source = tmp_path / "folder with space" / "exam.PDF"
    source.parent.mkdir()
    source.touch()
    uri = source.as_uri()
    monkeypatch.setattr(exam_preprocessor.sys, "argv", ["exam_preprocessor.py", "--in", uri])

    args = exam_preprocessor.parse_args()
    paths, is_default = common.resolve_inputs("giai_de_input", common.DE_THI_DIR, args.input_path)

    assert args.input_path == [uri]
    assert paths == [source]
    assert is_default is False


def test_review_chunks_batch_thirty_questions_across_pages():
    questions = [
        QuestionItem(
            id=f"Q{i}",
            q_num=str(i),
            stem=f"Câu hỏi {i}",
            page_idx=i // 3,
        )
        for i in range(31)
    ]

    chunks = _review_chunks(questions)

    assert [len(chunk) for chunk in chunks] == [30, 1]
    assert len({q.page_idx for q in chunks[0]}) > 1


def test_review_cache_hit_is_logged_and_does_not_require_api_key(
    tmp_path, monkeypatch, capsys
):
    source = tmp_path / "exam.pdf"
    source.write_bytes(b"pdf source")
    monkeypatch.setattr(common, "EXAM_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    calls = []

    def call_review(*args):
        calls.append(args)
        return '{"fixes":[]}'

    monkeypatch.setattr(exam_preprocessor, "_call_review_model", call_review)
    questions = [_question()]
    first = exam_preprocessor.review_questions_with_ai(
        questions, None, source
    )

    monkeypatch.delenv("GEMINI_API_KEY")
    second = exam_preprocessor.review_questions_with_ai(
        questions, None, source
    )
    output = capsys.readouterr().out

    assert len(calls) == 1
    assert [q.id for q in first] == [q.id for q in second]
    assert "MISS" in output and "không có file cache" in output
    assert "HIT" in output and "key=" in output and "file=" in output


def test_review_cache_resumes_successful_chunks_after_a_later_failure(
    tmp_path, monkeypatch, capsys
):
    source = tmp_path / "exam.pdf"
    source.write_bytes(b"pdf source")
    monkeypatch.setattr(common, "EXAM_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    questions = [
        _question(id=f"Q{i}", q_num=str(i), stem=f"Question {i}")
        for i in range(31)
    ]
    calls = 0

    def fail_second_group(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("temporary Gemini failure")
        return '{"fixes":[]}'

    monkeypatch.setattr(exam_preprocessor, "_call_review_model", fail_second_group)
    exam_preprocessor.review_questions_with_ai(questions, None, source)
    assert calls == 2

    resumed_calls = []
    monkeypatch.setattr(
        exam_preprocessor,
        "_call_review_model",
        lambda *args: resumed_calls.append(args) or '{"fixes":[]}',
    )
    result = exam_preprocessor.review_questions_with_ai(questions, None, source)
    output = capsys.readouterr().out

    assert len(resumed_calls) == 1
    assert len(result) == len(questions)
    assert "checkpoint nhóm: 1/2" in output
    assert "nhóm 1/2 HIT" in output
    assert "đã lưu cache hoàn chỉnh" in output


def test_force_review_failure_preserves_existing_complete_cache(
    tmp_path, monkeypatch, capsys
):
    source = tmp_path / "exam.pdf"
    source.write_bytes(b"pdf source")
    monkeypatch.setattr(common, "EXAM_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    questions = [
        _question(id=f"Q{i}", q_num=str(i), stem=f"Question {i}")
        for i in range(31)
    ]
    monkeypatch.setattr(
        exam_preprocessor, "_call_review_model", lambda *args: '{"fixes":[]}'
    )
    exam_preprocessor.review_questions_with_ai(questions, None, source)
    cache_path, _ = exam_preprocessor._review_cache_paths(
        source, exam_preprocessor._pdf_digest(source)
    )
    original_cache = cache_path.read_bytes()

    calls = 0

    def fail_second_group(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("temporary Gemini failure")
        return '{"fixes":[]}'

    monkeypatch.setattr(exam_preprocessor, "_call_review_model", fail_second_group)
    exam_preprocessor.review_questions_with_ai(
        questions, None, source, force=True
    )
    output = capsys.readouterr().out

    assert calls == 2
    assert cache_path.read_bytes() == original_cache
    assert "giữ nguyên file cache chính cũ, không thay thế" in output


def test_review_cache_model_change_reports_fingerprint_miss(
    tmp_path, monkeypatch, capsys
):
    source = tmp_path / "exam.pdf"
    source.write_bytes(b"pdf source")
    monkeypatch.setattr(common, "EXAM_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(exam_preprocessor, "_call_review_model", lambda *args: '{"fixes":[]}')
    questions = [_question()]
    exam_preprocessor.review_questions_with_ai(questions, None, source)

    monkeypatch.setenv("EXAM_REVIEW_GEMINI_MODEL", "different-model")
    exam_preprocessor.review_questions_with_ai(questions, None, source)
    output = capsys.readouterr().out

    assert "MISS" in output
    assert "model khác (gemini-3.8-flash → different-model)" in output


def test_review_fingerprint_ignores_image_path_but_keeps_question_content(
    monkeypatch,
):
    monkeypatch.delenv("EXAM_REVIEW_GEMINI_FALLBACK_MODEL", raising=False)
    assert exam_preprocessor._review_fallback_model() == ""
    original = _question(image_path="/first/location/page.png")
    moved = _question(image_path="/second/location/page.png")
    changed = _question(
        image_path="/first/location/page.png",
        stem="Nội dung câu hỏi đã thay đổi.",
    )

    original_fingerprint = exam_preprocessor._review_fingerprint(
        [original], "model", fallback_model="", pdf_hash="pdf-hash"
    )
    moved_fingerprint = exam_preprocessor._review_fingerprint(
        [moved], "model", fallback_model="", pdf_hash="pdf-hash"
    )
    changed_fingerprint = exam_preprocessor._review_fingerprint(
        [changed], "model", fallback_model="", pdf_hash="pdf-hash"
    )

    assert original_fingerprint == moved_fingerprint
    assert original_fingerprint != changed_fingerprint


def test_review_restores_complete_group_checkpoints_without_api_key(
    tmp_path, monkeypatch, capsys
):
    source = tmp_path / "exam.pdf"
    source.write_bytes(b"pdf source")
    monkeypatch.setattr(common, "EXAM_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    calls = []

    def call_review(*args):
        calls.append(args)
        return '{"fixes":[]}'

    monkeypatch.setattr(exam_preprocessor, "_call_review_model", call_review)
    questions = [_question()]
    first = exam_preprocessor.review_questions_with_ai(
        questions, None, source
    )
    cache_path, _ = exam_preprocessor._review_cache_paths(
        source, exam_preprocessor._pdf_digest(source)
    )
    cached = json.loads(cache_path.read_text(encoding="utf-8"))
    cached.pop("questions")
    cache_path.write_text(
        json.dumps(cached, ensure_ascii=False), encoding="utf-8"
    )

    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    restored = exam_preprocessor.review_questions_with_ai(
        questions, None, source
    )
    output = capsys.readouterr().out

    assert len(calls) == 1
    assert [question.id for question in restored] == [
        question.id for question in first
    ]
    assert "khôi phục đủ 1 checkpoint nhóm" in output
    assert "Bỏ qua" not in output


def test_review_hashes_pdf_once_per_cache_run(tmp_path, monkeypatch):
    source = tmp_path / "exam.pdf"
    source.write_bytes(b"pdf source")
    monkeypatch.setattr(common, "EXAM_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    hash_calls = []
    real_digest = exam_preprocessor._pdf_digest

    def count_digest(path):
        hash_calls.append(path)
        return real_digest(path)

    monkeypatch.setattr(exam_preprocessor, "_pdf_digest", count_digest)
    monkeypatch.setattr(
        exam_preprocessor, "_call_review_model", lambda *args: '{"fixes":[]}'
    )

    exam_preprocessor.review_questions_with_ai(
        [_question()], None, source
    )

    assert hash_calls == [source]


def test_review_retries_overload_then_uses_configured_fallback(
    monkeypatch, capsys
):
    class OverloadedError(Exception):
        code = 503

    calls = []
    waits = []

    def request_review(system, user_text, pngs, model, key):
        calls.append((model, key))
        if model == "primary-model":
            raise OverloadedError("service unavailable")
        return "fallback response"

    monkeypatch.setattr(
        exam_preprocessor, "_request_review_model", request_review
    )
    monkeypatch.setattr(exam_preprocessor.time, "sleep", waits.append)
    monkeypatch.setattr(
        exam_preprocessor.random,
        "uniform",
        lambda low, high: (low + high) / 2,
    )
    monkeypatch.setenv(
        "EXAM_REVIEW_GEMINI_FALLBACK_MODEL", "backup-model"
    )

    response = exam_preprocessor._call_review_model(
        "system",
        "user",
        [],
        "primary-model",
        ["test-key"],
    )
    output = capsys.readouterr().out

    assert response == "fallback response"
    assert calls == [("primary-model", "test-key")] * 6 + [
        ("backup-model", "test-key")
    ]
    assert waits == [5, 15, 45, 90, 180]
    assert "lần thử 1/6" in output
    assert "mã lỗi=503" in output
    assert "model=primary-model" in output
    assert "model dự phòng backup-model" in output
    assert "model=backup-model" in output


def test_review_rotates_key_for_authentication_failure(monkeypatch, capsys):
    class ForbiddenError(Exception):
        code = 403

    calls = []

    def request_review(system, user_text, pngs, model, key):
        calls.append(key)
        if key == "first-key":
            raise ForbiddenError("permission denied")
        return "response"

    monkeypatch.setattr(
        exam_preprocessor, "_request_review_model", request_review
    )

    response = exam_preprocessor._call_review_model(
        "system",
        "user",
        [],
        "primary-model",
        ["first-key", "second-key"],
        "",
    )
    output = capsys.readouterr().out

    assert response == "response"
    assert calls == ["first-key", "second-key"]
    assert "mã lỗi=403" in output
    assert "chờ 0s, xoay key" in output


def test_review_rotates_key_for_explicit_quota_429(monkeypatch, capsys):
    class QuotaError(Exception):
        code = 429

    calls = []

    def request_review(system, user_text, pngs, model, key):
        calls.append(key)
        if key == "first-key":
            raise QuotaError("Quota exceeded for this API key")
        return "response"

    monkeypatch.setattr(
        exam_preprocessor, "_request_review_model", request_review
    )

    response = exam_preprocessor._call_review_model(
        "system",
        "user",
        [],
        "primary-model",
        ["first-key", "second-key"],
        "",
    )
    output = capsys.readouterr().out

    assert response == "response"
    assert calls == ["first-key", "second-key"]
    assert "mã lỗi=429" in output
    assert "chờ 0s, xoay key" in output


def test_review_retries_rate_limit_with_jitter(monkeypatch, capsys):
    class RateLimitError(Exception):
        code = 429

    calls = []
    waits = []

    def request_review(system, user_text, pngs, model, key):
        calls.append(model)
        if len(calls) == 1:
            raise RateLimitError("resource exhausted")
        return "primary response"

    monkeypatch.setattr(
        exam_preprocessor, "_request_review_model", request_review
    )
    monkeypatch.setattr(exam_preprocessor.time, "sleep", waits.append)
    monkeypatch.setattr(
        exam_preprocessor.random,
        "uniform",
        lambda low, high: (low + high) / 2,
    )

    response = exam_preprocessor._call_review_model(
        "system",
        "user",
        [],
        "primary-model",
        ["test-key"],
        "backup-model",
    )
    output = capsys.readouterr().out

    assert response == "primary response"
    assert calls == ["primary-model", "primary-model"]
    assert waits == [5]
    assert "mã lỗi=429" in output
    assert "chờ 5.0s" in output


def test_review_split_keeps_ids_question_numbers_and_raw_key():
    question = _question(raw_key="B", colored_opt_idx=[1])
    items, reason = _validate_review_items(question, [
        {
            "q_num": "59",
            "stem": "Bệnh nhân đau ngực.",
            "options": question.options,
        },
        {
            "q_num": "60",
            "stem": "Hỏi biến chứng nào?",
            "options": [
                "A. Theo dõi",
                "B. Dùng thuốc",
                "C. Phẫu thuật",
                "D. Không xử trí",
            ],
        },
    ])

    assert reason == ""
    reviewed = _build_reviewed(question, items)
    assert [(q.id, q.q_num, q.raw_key) for q in reviewed] == [
        ("Q59_1", "59", "B"),
        ("Q59_1_s2", "60", "B"),
    ]


def test_review_rejects_new_number_not_in_source():
    question = _question()
    items, reason = _validate_review_items(question, [{
        "q_num": "59",
        "stem": "Dùng liều 999 mg mỗi ngày.",
        "options": question.options,
    }])

    assert items is None
    assert "số liệu/đơn vị mới" in reason


def test_review_normalizes_empty_option_to_empty_answer_marker():
    question = _question()
    items, reason = _validate_review_items(question, [{
        "q_num": "59",
        "stem": question.stem,
        "options": [
            question.options[0],
            "B.",
            question.options[2],
            question.options[3],
        ],
    }])

    assert reason == ""
    assert items[0]["options"][1] == "B. đáp án trống"


def test_duplicate_options_keep_raw_key_decimal_distinction_and_are_idempotent():
    question = QuestionItem(
        id="Q1_1",
        q_num="1",
        stem="Câu hỏi",
        options=["A. 1,5 mg", "B. 15 mg", "C. 1,5 mg", "D. đáp án trống"],
        raw_key="C",
    )

    first_log = mark_duplicate_options([question])
    assert question.options == [
        "A. đáp án trùng với C",
        "B. 15 mg",
        "C. 1,5 mg",
        "D. đáp án trống",
    ]
    assert question.raw_key == "C"
    assert first_log
    assert mark_duplicate_options([question]) == []


def test_review_rejects_reordered_option_bodies():
    question = _question()
    items, reason = _validate_review_items(question, [{
        "q_num": "59",
        "stem": question.stem,
        "options": [
            "A. Dùng thuốc",
            "B. Theo dõi",
            "C. Phẫu thuật",
            "D. Không xử trí",
        ],
    }])

    assert items is None
    assert "bị thay đổi/đảo chỗ" in reason


def test_review_rejects_changed_numeric_unit():
    question = _question(
        stem="Liều thuốc là 5 mg mỗi ngày.",
        options=["A. Tăng liều", "B. Giảm liều", "C. Không đổi", "D. Ngừng thuốc"],
    )
    items, reason = _validate_review_items(question, [{
        "q_num": "59",
        "stem": "Liều thuốc là 5 g mỗi ngày.",
        "options": question.options,
    }])

    assert items is None
    assert "đơn vị" in reason.lower() or "số liệu" in reason.lower()


def test_deepseek_disabled_does_not_allow_router_to_select_it(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_giai_de", " false ")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ambient-test-key")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")

    def reload_dotenv():
        monkeypatch.setenv("DEEPSEEK_API_KEY", "dotenv-test-key")

    monkeypatch.setattr(common, "load_project_env", reload_dotenv)
    enabled = exam_solver._configure_deepseek()
    router = exam_solver._make_router("", "", enabled)

    assert enabled is False
    assert router.describe_next()[0] != "DeepSeek API"


def test_deepseek_enabled_allows_router_to_select_it(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_giai_de", " true ")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-test-key")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
    monkeypatch.setattr(common, "load_project_env", lambda: None)

    enabled = exam_solver._configure_deepseek()
    router = exam_solver._make_router("", "", enabled)

    assert enabled is True
    assert router.describe_next()[0] == "DeepSeek API"


def test_three_file_pipeline_overlaps_stages_without_parallel_notebook_calls(
    monkeypatch, tmp_path
):
    asyncio.run(_check_three_file_pipeline(monkeypatch, tmp_path))


async def _check_three_file_pipeline(monkeypatch, tmp_path):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(exam_solver, "DEFAULT_CACHE_DIR", tmp_path / "cache")
    pdfs = [tmp_path / f"{i}.pdf" for i in range(3)]
    for path in pdfs:
        path.write_bytes(b"test")
    jobs = [
        exam_solver.ExamJob(
            path, Path("/tmp"), "test", "Test", "off", []
        )
        for path in pdfs
    ]
    notebook_events = []
    events = []
    active_notebooks = 0
    max_active_notebooks = 0
    notebook_delay = 0.06
    solve_delay = 0.20

    async def stage_notebook(job, force, notebook_id):
        nonlocal active_notebooks, max_active_notebooks
        name = job.pdf_path.stem
        active_notebooks += 1
        max_active_notebooks = max(max_active_notebooks, active_notebooks)
        notebook_events.append(name)
        events.append(("notebook-start", name, time.monotonic()))
        await asyncio.sleep(notebook_delay)
        events.append(("notebook-end", name, time.monotonic()))
        active_notebooks -= 1
        return exam_solver.NotebookResult([], {}, {})

    async def stage_solve(job, nb, *args):
        name = job.pdf_path.stem
        events.append(("solve-start", name, time.monotonic()))
        await asyncio.sleep(solve_delay)
        events.append(("solve-end", name, time.monotonic()))

    monkeypatch.setattr(common, "read_notebook_id", lambda: "notebook")
    monkeypatch.setattr(exam_solver, "_stage_notebook", stage_notebook)
    monkeypatch.setattr(exam_solver, "_stage_solve", stage_solve)
    monkeypatch.setenv("DEEPSEEK_giai_de", "false")

    started = time.monotonic()
    failures, stop = await exam_solver.run_pipeline(
        jobs, force=False, web_model="", web_gem="", backend="auto"
    )
    elapsed = time.monotonic() - started

    notebook_end = {
        name: moment for kind, name, moment in events if kind == "notebook-end"
    }
    solve_start = {
        name: moment for kind, name, moment in events if kind == "solve-start"
    }
    assert not failures
    assert not stop
    assert notebook_events == ["0", "1", "2"]
    assert max_active_notebooks == 1
    assert all(notebook_end[name] < solve_start[name] for name in notebook_end)
    assert elapsed < len(jobs) * (notebook_delay + solve_delay)


def test_notebook_stop_still_solves_files_already_completed(monkeypatch, tmp_path):
    asyncio.run(_check_notebook_stop_drains_completed_files(monkeypatch, tmp_path))


async def _check_notebook_stop_drains_completed_files(monkeypatch, tmp_path):
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(exam_solver, "DEFAULT_CACHE_DIR", tmp_path / "cache")
    pdfs = [tmp_path / f"{i}.pdf" for i in range(3)]
    for path in pdfs:
        path.write_bytes(b"test")
    jobs = [
        exam_solver.ExamJob(
            path, Path("/tmp"), "test", "Test", "off", []
        )
        for path in pdfs
    ]
    solved = []

    async def stage_notebook(job, force, notebook_id):
        if job.pdf_path.stem == "1":
            raise exam_solver.NotebookStop("quota stop")
        return exam_solver.NotebookResult([], {}, {})

    async def stage_solve(job, nb, *args):
        solved.append(job.pdf_path.stem)

    monkeypatch.setattr(common, "read_notebook_id", lambda: "notebook")
    monkeypatch.setattr(exam_solver, "_stage_notebook", stage_notebook)
    monkeypatch.setattr(exam_solver, "_stage_solve", stage_solve)
    monkeypatch.setenv("DEEPSEEK_giai_de", "false")

    failures, stop = await exam_solver.run_pipeline(
        jobs, force=False, web_model="", web_gem="", backend="auto"
    )

    assert not failures
    assert stop == "quota stop"
    assert solved == ["0"]
