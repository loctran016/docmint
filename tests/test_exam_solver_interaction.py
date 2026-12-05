import asyncio
import sys
import types
from pathlib import Path

import pytest

from src.core import common
from src.llm import exam_solver
from src.llm import exam_preprocessor
from src.llm.exam_preprocessor import (
    QuestionItem,
    configure_formula_mode,
    slugify_vi,
)


def test_slugify_vi_removes_vietnamese_diacritics():
    assert slugify_vi("Nội tiết") == "noi-tiet"
    assert slugify_vi("Đại học Đường/Da liễu") == "dai-hoc-duong-da-lieu"


def test_configure_formula_mode_lists_math_questions_and_caps_output(
    monkeypatch,
    capsys,
):
    questions = [
        QuestionItem(
            id=f"Q{i}_i",
            q_num=str(i),
            stem=(
                "Tính BMI ở một bệnh nhân nặng 70 kg "
                + ("nội dung kiểm tra " * 10)
            ),
        )
        for i in range(1, 18)
    ]

    monkeypatch.setattr("builtins.input", lambda: "")
    mode = configure_formula_mode(questions)
    output = capsys.readouterr().out

    assert mode == "calc_only"
    assert "[Pre-Router] Phát hiện 17/17" in output
    assert "Câu 1:" in output
    assert "Câu 15:" in output
    assert "Câu 16:" not in output
    assert "... và 2 câu khác" in output
    assert "[1] Chỉ câu tính toán" in output
    assert "[2] Toàn bộ câu hỏi" in output
    assert "[3] Chỉ câu lý thuyết" in output
    assert "(Enter=1)" in output


def test_gemini_web_engine_runs_inside_asyncio_run(monkeypatch):
    fake_module = types.ModuleType("gemini_webapi")

    class FakeResponse:
        text = "```\n{\"\u0110\u00e1p\": \"ok\"}\n```"

    class FakeGeminiClient:
        def __init__(self, *args, **kwargs):
            pass

        async def init(self, **kwargs):
            return None

        async def generate_content(self, prompt, **kwargs):
            return FakeResponse()

        async def close(self):
            return None

    fake_module.GeminiClient = FakeGeminiClient
    monkeypatch.setitem(sys.modules, "gemini_webapi", fake_module)

    from src.core.llm_router import GeminiWebEngine

    async def call_from_running_loop():
        engine = GeminiWebEngine(delay=(0, 0))
        try:
            return engine.generate("Hệ thống", "Nội dung")
        finally:
            engine.close()

    result = asyncio.run(call_from_running_loop())
    assert "ok" in result


def test_auto_save_resume_counts_and_missing_batches(tmp_path):
    from src.llm.exam_solver import (
        _atomic_json_write,
        _gemini_notebook_confirmation,
        _json_hash,
        _load_json,
    )

    rag_path = tmp_path / "notebook_rag.json"
    rag = {f"Q{i}": f"fact-{i}" for i in range(1, 31)}
    _atomic_json_write(rag_path, {"rag_by_id": rag})
    loaded = _load_json(rag_path)["rag_by_id"]

    prompt = _gemini_notebook_confirmation(
        done=len(loaded),
        theory_count=60,
        image_count=12,
    )
    assert "Đã trích xuất dữ liệu từ Gemini Notebook cho 30/60" in prompt
    assert "tiếp tục trích xuất 30 câu còn lại" in prompt
    assert "còn lại 12 câu hình ảnh" in prompt
    assert len(loaded) == 30

    subbatches = [{"questions": [{"id": f"Q{i}"}], "require_formula_work": False} for i in range(1, 7)]
    batch_results = {
        _json_hash(subbatches[0]): {"results": []},
        _json_hash(subbatches[1]): {"results": []},
    }
    batch_path = tmp_path / "llm_batches.json"
    _atomic_json_write(batch_path, {"batches": batch_results})
    loaded_batches = _load_json(batch_path)["batches"]
    missing = [
        batch for batch in subbatches
        if _json_hash(batch) not in loaded_batches
    ]
    assert len(loaded_batches) == 2
    assert len(missing) == 4


def test_step2_classification_sends_at_most_ten_questions_per_request(
    tmp_path,
    monkeypatch,
):
    import json

    cache_path = tmp_path / "exam_step2_grouped.json"
    monkeypatch.setattr(
        exam_solver, "_resolve_cache_path", lambda *args: cache_path
    )
    monkeypatch.setattr(
        exam_solver,
        "render_prompt",
        lambda name, **kwargs: kwargs["data"],
    )

    class FakeNotebookClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    requests = []

    async def ask_with_retry(client, notebook_id, prompt, **kwargs):
        requests.append(json.loads(prompt))
        return '{"groups":[]}'

    monkeypatch.setattr(
        common, "notebooklm_client", lambda **kwargs: FakeNotebookClient()
    )
    monkeypatch.setattr(common, "ask_with_retry", ask_with_retry)
    questions = [
        QuestionItem(
            id=f"Q{i}",
            q_num=str(i),
            stem=f"Câu hỏi {i}",
            bucket="short",
            hint_group=1,
        )
        for i in range(21)
    ]

    grouped = asyncio.run(
        exam_solver._step2_classify("exam", questions, "notebook", False)
    )

    assert [len(request) for request in requests] == [10, 10, 1]
    assert len(grouped) == 21


def test_notebook_rate_limit_detection_uses_chaterror_name_and_limit_text():
    class ChatError(Exception):
        pass

    assert common.is_notebook_rate_limited(
        ChatError("Chat request was rate limited")
    )
    assert common.is_notebook_rate_limited(
        RuntimeError("HTTP 429: too many requests")
    )
    assert not common.is_notebook_rate_limited(ChatError("Request rejected"))
    assert not common.is_notebook_rate_limited(
        RuntimeError("Request rejected")
    )


def test_notebook_rate_limit_detection_ignores_429_inside_ids():
    class ChatError(Exception):
        pass

    assert not common.is_notebook_rate_limited(
        RuntimeError("Request failed for notebook 8f3a4294-1b2c")
    )
    assert not common.is_notebook_rate_limited(
        RuntimeError("Request failed for item 14290")
    )
    assert common.is_notebook_rate_limited(
        RuntimeError("HTTP 429: too many requests")
    )
    assert common.is_notebook_rate_limited(
        ChatError("Chat request was rate limited or rejected by the API")
    )


def test_ask_with_retry_raises_rate_limit_without_short_retries(capsys):
    class ChatError(Exception):
        pass

    class FakeChat:
        calls = 0

        async def ask(self, notebook_id, prompt):
            self.calls += 1
            raise ChatError(
                "Chat request was rate limited or rejected by the API"
            )

    class FakeClient:
        chat = FakeChat()

    with pytest.raises(common.NotebookRateLimited):
        asyncio.run(common.ask_with_retry(
            FakeClient(), "notebook", "prompt", raise_on_rate_limit=True
        ))

    assert FakeClient.chat.calls == 1
    assert capsys.readouterr().out.count("Lỗi (lần 1/3)") == 1


def test_step2_rate_limit_saves_only_classified_questions(tmp_path, monkeypatch):
    import json

    cache_path = tmp_path / "step2.json"
    monkeypatch.setattr(
        exam_solver, "_resolve_cache_path", lambda *args: cache_path
    )
    monkeypatch.setattr(exam_solver, "STEP2_CLASSIFY_BATCH_SIZE", 1)
    monkeypatch.setattr(exam_solver, "render_prompt", lambda name, **kwargs: kwargs["data"])

    class FakeNotebookClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    calls = 0

    async def ask_with_retry(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return '{"groups":[{"id":"Q1","group_id":2}]}'
        raise common.NotebookRateLimited("quota")

    async def no_wait(seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    monkeypatch.setattr(
        common, "notebooklm_client", lambda **kwargs: FakeNotebookClient()
    )
    monkeypatch.setattr(common, "ask_with_retry", ask_with_retry)
    questions = [
        QuestionItem(id=f"Q{i}", q_num=str(i), stem=f"Câu {i}", bucket="short")
        for i in (1, 2)
    ]

    with pytest.raises(exam_solver.NotebookStop):
        asyncio.run(
            exam_solver._step2_classify("exam", questions, "notebook", False)
        )

    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert saved["group_by_id"] == {"Q1": 2}
    assert saved["hash_by_id"] == {"Q1": exam_solver._q_hash(questions[0])}


def test_empty_rag_cleanup_removes_empty_values_once(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(exam_solver, "DEFAULT_CACHE_DIR", tmp_path / "cache")
    file_key = "source"
    source_hash = "hash"
    rag_path = exam_solver._resolve_cache_path(
        file_key, "step3_rag", source_hash
    )
    checkpoint_dir = tmp_path / "checkpoints"
    checkpoint_path = checkpoint_dir / "notebook_rag.json"
    rag_path.parent.mkdir(parents=True)
    checkpoint_dir.mkdir()
    content = {
        "exam_id": "exam",
        "source_hash": source_hash,
        "rag_by_id": {"Q1": " ", "Q2": "facts"},
        "hash_by_id": {"Q1": "h1", "Q2": "h2"},
    }
    for path in (rag_path, checkpoint_path):
        path.write_text(json.dumps(content), encoding="utf-8")

    exam_solver._cleanup_empty_rag_once(
        file_key, source_hash, checkpoint_dir
    )

    for path in (rag_path, checkpoint_path):
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["rag_by_id"] == {"Q2": "facts"}
        assert saved["hash_by_id"] == {"Q2": "h2"}
        assert saved["empty_rag_cleaned"] is True
        assert list(path.parent.glob(f"{path.name}.bak.*"))

    saved = json.loads(rag_path.read_text(encoding="utf-8"))
    saved["rag_by_id"]["Q3"] = ""
    rag_path.write_text(json.dumps(saved), encoding="utf-8")
    exam_solver._cleanup_empty_rag_once(file_key, source_hash, checkpoint_dir)
    assert "Q3" in json.loads(rag_path.read_text(encoding="utf-8"))["rag_by_id"]


def test_step3_rate_limit_does_not_save_empty_result(tmp_path, monkeypatch):
    import json

    cache_path = tmp_path / "exam_step3_rag.json"
    monkeypatch.setattr(
        exam_solver, "_resolve_cache_path", lambda *args: cache_path
    )

    class FakeNotebookClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    calls = 0

    async def ask_with_retry(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return '{"rag":[{"id":"Q1","facts":"dữ liệu Q1"}]}'
        raise common.NotebookRateLimited("rate limited")

    sleeps = []

    async def no_wait(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    monkeypatch.setattr(
        common, "notebooklm_client", lambda **kwargs: FakeNotebookClient()
    )
    monkeypatch.setattr(common, "ask_with_retry", ask_with_retry)
    questions = [
        QuestionItem(
            id=f"Q{i}",
            q_num=str(i),
            stem=f"Câu hỏi {i}",
            options=["A. Một", "B. Hai"],
            bucket="short",
        )
        for i in (1, 2)
    ]

    with pytest.raises(exam_solver.NotebookStop):
        asyncio.run(
            exam_solver._step3_rag(
                "exam", questions, {}, "notebook", False, tmp_path / "checkpoint"
            )
        )

    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert saved["rag_by_id"] == {"Q1": "dữ liệu Q1"}
    assert "Q2" not in saved["rag_by_id"]
    assert "Q2" not in saved["hash_by_id"]
    assert all(value.strip() for value in saved["rag_by_id"].values())
    assert sleeps == [exam_solver.NOTEBOOK_RATE_LIMIT_WAIT_SECONDS]


def test_step3_rate_limit_waits_then_succeeds(tmp_path, monkeypatch):
    import json

    cache_path = tmp_path / "exam_step3_rag.json"
    monkeypatch.setattr(
        exam_solver, "_resolve_cache_path", lambda *args: cache_path
    )

    class FakeNotebookClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    calls = 0

    async def ask_with_retry(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise common.NotebookRateLimited("rate limited")
        return '{"rag":[{"id":"Q1","facts":"dữ liệu sau khi chờ"}]}'

    sleeps = []

    async def no_wait(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    monkeypatch.setattr(
        common, "notebooklm_client", lambda **kwargs: FakeNotebookClient()
    )
    monkeypatch.setattr(common, "ask_with_retry", ask_with_retry)
    question = QuestionItem(
        id="Q1",
        q_num="1",
        stem="Câu hỏi 1",
        options=["A. Một", "B. Hai"],
        bucket="short",
    )

    result = asyncio.run(
        exam_solver._step3_rag(
            "exam", [question], {}, "notebook", False, tmp_path / "checkpoint"
        )
    )

    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert result == {"Q1": "dữ liệu sau khi chờ"}
    assert sleeps == [exam_solver.NOTEBOOK_RATE_LIMIT_WAIT_SECONDS]
    assert saved["rag_by_id"] == {"Q1": "dữ liệu sau khi chờ"}
    assert calls == 2


def test_step3_preserves_old_cache_and_backups_each_new_result(
    tmp_path,
    monkeypatch,
):
    import json

    cache_path = tmp_path / "exam_step3_rag.json"
    question = QuestionItem(
        id="Q1",
        q_num="1",
        stem="Câu hỏi mới",
        options=["A. Một", "B. Hai"],
        bucket="short",
    )
    cache_path.write_text(
        json.dumps({
            "exam_id": "exam",
            "rag_by_id": {"Q1": "dữ liệu cũ", "Q0": "câu cũ đã bỏ"},
            "hash_by_id": {"Q1": "hash-khác"},
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        exam_solver, "_resolve_cache_path", lambda *args: cache_path
    )

    class FakeNotebookClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    async def ask_with_retry(*args, **kwargs):
        return '{"rag":[{"id":"Q1","facts":"dữ liệu mới"}]}'

    monkeypatch.setattr(
        common, "notebooklm_client", lambda **kwargs: FakeNotebookClient()
    )
    monkeypatch.setattr(common, "ask_with_retry", ask_with_retry)

    result = asyncio.run(
        exam_solver._step3_rag(
            "exam", [question], {}, "notebook", False, tmp_path / "checkpoint"
        )
    )

    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    backups = sorted(tmp_path.glob(f"{cache_path.name}.bak.*"))
    backup_data = [
        json.loads(path.read_text(encoding="utf-8")) for path in backups
    ]
    assert result == {"Q1": "dữ liệu mới"}
    assert saved["rag_by_id"] == {
        "Q1": "dữ liệu mới",
        "Q0": "câu cũ đã bỏ",
    }
    assert saved["hash_by_id"]["Q1"] == exam_solver._q_hash(question)
    assert len(backups) == 3
    assert saved["empty_rag_cleaned"] is True
    assert any(data["rag_by_id"]["Q1"] == "dữ liệu cũ" for data in backup_data)
    assert any(data["rag_by_id"]["Q1"] == "dữ liệu mới" for data in backup_data)


def test_main_runs_each_pdf_before_preprocessing_the_next(tmp_path, monkeypatch):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    monkeypatch.setattr(common, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(exam_solver, "DEFAULT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(exam_solver, "DEFAULT_IMG_DIR", tmp_path / "images")
    pdfs = [input_dir / "first.pdf", input_dir / "second.pdf"]
    for path in pdfs:
        path.touch()
    events = []
    notebook_log_calls = []

    monkeypatch.setattr(
        exam_solver,
        "parse_args",
        lambda: types.SimpleNamespace(
            deepseek=False,
            subject="",
            input_path=None,
            out=None,
            formula_mode="off",
            yes=True,
            no_ai_review=False,
            force=False,
            web_model="",
            web_gem="",
            backend="auto",
        ),
    )
    monkeypatch.setattr(exam_solver, "_load_dotenv_best_effort", lambda: None)
    monkeypatch.setattr(exam_solver, "_configure_deepseek", lambda: False)

    async def mock_log_active_notebook():
        notebook_log_calls.append("called")

    monkeypatch.setattr(common, "log_active_notebook", mock_log_active_notebook)
    monkeypatch.setattr(
        common,
        "resolve_inputs",
        lambda name, default, values: ([input_dir], False),
    )
    monkeypatch.setattr(
        common,
        "resolve_dir",
        lambda name, default, override=None: (tmp_path / "output", False),
    )
    monkeypatch.setattr(common, "announce_default_dirs", lambda *args: None)
    monkeypatch.setattr(exam_solver, "detect_subject_slug", lambda path: "test")
    monkeypatch.setattr(
        exam_solver, "detect_subject_label", lambda path, subject: "Test"
    )

    def preprocess(path, *args, **kwargs):
        events.append(("preprocess", Path(path).name))
        return [QuestionItem(id="Q1", q_num="1", stem="Câu hỏi")]

    monkeypatch.setattr(exam_solver, "preprocess_pdf", preprocess)
    monkeypatch.setattr(exam_solver, "_notebook_gate", lambda *args: True)

    async def run_pipeline(jobs, **kwargs):
        name = jobs[0].pdf_path.name
        events.append(("pipeline-start", name))
        await asyncio.sleep(0)
        events.append(("pipeline-done", name))
        return [], ""

    monkeypatch.setattr(exam_solver, "run_pipeline", run_pipeline)

    asyncio.run(exam_solver._main_async())

    assert events == [
        ("preprocess", "first.pdf"),
        ("pipeline-start", "first.pdf"),
        ("pipeline-done", "first.pdf"),
        ("preprocess", "second.pdf"),
        ("pipeline-start", "second.pdf"),
        ("pipeline-done", "second.pdf"),
    ]
    assert notebook_log_calls == ["called"]


def test_solver_tty_prompt_uses_effective_configured_default(tmp_path, monkeypatch):
    input_dir = tmp_path / "configured exams"
    input_dir.mkdir()
    config_dir = tmp_path / "config"
    monkeypatch.setattr(common, "DIR_CONFIG_FILE", config_dir / "dir.txt")
    common.write_dir_config("giai_de_input", str(input_dir))
    prompt_calls = []

    monkeypatch.setattr(exam_solver, "_can_prompt_for_input", lambda: True)
    monkeypatch.setattr(
        common,
        "prompt_dropped_paths",
        lambda *args: prompt_calls.append(args) or None,
    )

    paths, is_default = exam_solver._resolve_exam_inputs(None)

    assert paths == [input_dir]
    assert is_default is False
    assert str(input_dir) in prompt_calls[0][-1]


def test_solver_explicit_inputs_drop_missing_and_scan_case_insensitive_pdf(tmp_path, monkeypatch):
    input_dir = tmp_path / "first folder"
    input_dir.mkdir()
    pdf = input_dir / "exam.PDF"
    pdf.touch()
    missing = tmp_path / "missing folder"
    monkeypatch.setattr(exam_solver, "_can_prompt_for_input", lambda: False)
    monkeypatch.setattr(
        common,
        "prompt_dropped_paths",
        lambda *args: pytest.fail("explicit --in must not prompt"),
    )

    paths, is_default = exam_solver._resolve_exam_inputs([input_dir, missing])
    found = exam_solver._scan_exam_inputs(paths, (".pdf", ".md", ".txt", ".docx"))

    assert paths == [input_dir.resolve()]
    assert is_default is False
    assert found == [pdf]


def test_solver_folder_scan_reports_empty_and_unsupported_directories(tmp_path, capsys):
    empty = tmp_path / "empty"
    unsupported = tmp_path / "unsupported"
    empty.mkdir()
    unsupported.mkdir()
    (unsupported / "notes.bin").touch()

    assert exam_solver._scan_exam_inputs([empty, unsupported], (".pdf", ".md")) == []
    output = capsys.readouterr().out
    assert f"Thư mục rỗng: {empty}" in output
    assert f"Thư mục có file nhưng không có định dạng được hỗ trợ: {unsupported}" in output


def test_exam_input_prompt_is_disabled_for_ci_tty(monkeypatch):
    class TTY:
        @staticmethod
        def isatty():
            return True

    fake_sys = types.SimpleNamespace(stdin=TTY(), stdout=TTY())
    monkeypatch.setattr(exam_solver, "sys", fake_sys)
    monkeypatch.setattr(exam_preprocessor, "sys", fake_sys)
    monkeypatch.setenv("CI", "true")

    assert exam_solver._can_prompt_for_input() is False
    assert exam_preprocessor._can_prompt_for_input() is False


def test_llm_router_uses_deepseek_before_gemini(monkeypatch):
    from src.core.llm_router import LLMRouter

    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-test")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-chat")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    router = LLMRouter()

    monkeypatch.setattr(
        router,
        "_call_deepseek_json",
        lambda system, user: {"answer": "deepseek"},
    )
    monkeypatch.setattr(
        router,
        "_call_gemini_api_json",
        lambda *args, **kwargs: {"answer": "gemini"},
    )
    result = router.generate_json("system", "user")
    assert result["answer"] == "deepseek"


def test_llm_router_vision_skips_deepseek(monkeypatch):
    from src.core.llm_router import LLMRouter

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    router = LLMRouter()
    called = {"gemini": 0, "web": 0}

    monkeypatch.setattr(
        router,
        "_call_gemini_api_json",
        lambda *args, **kwargs: called.update(gemini=1) or {"answer": "ok"},
    )
    monkeypatch.setattr(
        router,
        "_get_web",
        lambda: types.SimpleNamespace(
            generate=lambda *args, **kwargs: called.update(web=1) or '{"answer":"web"}'
        ),
    )
    result = router.generate_json("system", "user", image_path="/tmp/test.jpg")
    assert result["answer"] == "ok"
    assert called == {"gemini": 1, "web": 0}
