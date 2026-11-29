import asyncio
import time
from pathlib import Path

from src.core import common
from src.llm import exam_solver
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
