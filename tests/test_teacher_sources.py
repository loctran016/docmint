import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.ingest import upload_sources
from src.ingest.transcripts import get_medical_transcript
from src.menus import menu_nguon_gv


def test_check_note_passes_string_path(monkeypatch, tmp_path):
    note = tmp_path / "Nội Tiết có dấu.md"
    note.write_text("Ghi chú", encoding="utf-8")
    monkeypatch.setattr(menu_nguon_gv.m, "clear", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.m, "pause", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.m, "need_uv", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "need_id", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "ask", lambda _: "Nội Tiết")
    monkeypatch.setattr(menu_nguon_gv.m, "out_root", lambda: tmp_path)
    monkeypatch.setattr(menu_nguon_gv.common, "prompt_dropped_paths", lambda *args: [note])
    run = Mock()
    monkeypatch.setattr(menu_nguon_gv.m, "exec_uv", run)
    menu_nguon_gv.do_check_note()
    args = run.call_args.args
    assert args[args.index("--note") + 1] == str(note)
    assert all(isinstance(arg, str) for arg in args)


def test_slides_menu_accepts_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(menu_nguon_gv.m, "clear", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.m, "pause", lambda: None)
    monkeypatch.setattr(menu_nguon_gv, "need_key", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "ask", lambda _: "gemini-3.6-flash")
    out = tmp_path / "checkpoint"
    out.mkdir()
    select = Mock(side_effect=[[tmp_path], [out]])
    run = Mock()
    monkeypatch.setattr(menu_nguon_gv.common, "prompt_dropped_paths", select)
    monkeypatch.setattr(menu_nguon_gv.m, "exec_uv", run)
    menu_nguon_gv.do_slides()
    assert select.call_args_list[0].args[1] == "any"
    assert select.call_args_list[1].args[1] == "dir"
    assert run.call_args.args[1] == str(tmp_path)
    assert run.call_args.args[3] == str(out)
    assert run.call_args.args[4:] == ("--model", "gemini-3.6-flash")


def test_slides_menu_uses_configured_output_default_on_enter(monkeypatch, tmp_path):
    source = tmp_path / "slides"
    output = tmp_path / "configured checkpoint"
    source.mkdir()
    output.mkdir()
    config_file = tmp_path / "config" / "dir.txt"
    monkeypatch.setattr(menu_nguon_gv.common, "DIR_CONFIG_FILE", config_file)
    menu_nguon_gv.common.write_dir_config("slides_to_md_input", str(source))
    menu_nguon_gv.common.write_dir_config("slides_to_md_output", str(output))
    monkeypatch.setattr(menu_nguon_gv.m, "clear", lambda: None)
    monkeypatch.setattr(menu_nguon_gv, "need_key", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "ask", lambda _: "")
    select = Mock(side_effect=[None, None])
    monkeypatch.setattr(menu_nguon_gv.common, "prompt_dropped_paths", select)
    run = Mock()
    monkeypatch.setattr(menu_nguon_gv.m, "exec_uv", run)

    menu_nguon_gv.do_slides()

    assert select.call_args_list[0].args[-1] == str(source.resolve())
    assert select.call_args_list[1].args[-1] == output.resolve()
    assert run.call_args.args[3] == str(output.resolve())


def test_upload_menu_uses_configured_default_and_stops_on_invalid(monkeypatch, tmp_path):
    source = tmp_path / "markdown source"
    source.mkdir()
    (source / "note.md").write_text("note", encoding="utf-8")
    config_file = tmp_path / "config" / "dir.txt"
    monkeypatch.setattr(menu_nguon_gv.common, "DIR_CONFIG_FILE", config_file)
    menu_nguon_gv.common.write_dir_config("process_book_output", str(source))
    monkeypatch.setattr(menu_nguon_gv.m, "clear", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.m, "need_uv", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "need_id", lambda: True)
    monkeypatch.setattr(menu_nguon_gv, "choose", lambda *args: "SGK")
    monkeypatch.setattr(menu_nguon_gv.m, "ask", lambda _: "")
    monkeypatch.setattr(menu_nguon_gv, "yes", lambda *args, **kwargs: False)
    prompts = Mock(return_value=None)
    monkeypatch.setattr(menu_nguon_gv.common, "prompt_dropped_paths", prompts)
    run = Mock()
    monkeypatch.setattr(menu_nguon_gv.m, "exec_uv", run)

    menu_nguon_gv.do_upload()

    assert prompts.call_args.args[-1] == source.resolve()
    assert str(source.resolve()) in run.call_args.args

    prompts.return_value = []
    run.reset_mock()
    menu_nguon_gv.do_upload()
    run.assert_not_called()


def test_transcript_import_works_as_package(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEYS", raising=False)
    with pytest.raises(SystemExit, match="GROQ_API_KEYS"):
        get_medical_transcript.run_groq_backend(SimpleNamespace())


class _Sources:
    def __init__(self, initial, rename_works=True):
        self.entries = list(initial)
        self.rename_works = rename_works
        self.calls = []

    async def list(self, notebook):
        return self.entries[:]

    async def add_file(self, notebook, path, **kwargs):
        self.calls.append(kwargs)
        title = kwargs["title"] if self.rename_works else Path(path).name
        item = SimpleNamespace(id="new", title=title)
        self.entries.append(item)
        return item

    async def wait_for_sources(self, notebook, ids, timeout):
        return None


class _Client:
    def __init__(self, sources):
        self.sources = sources
        self.settings = SimpleNamespace(get_account_limits=self._limits)

    async def _limits(self):
        return SimpleNamespace(source_limit=100)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


def _run_upload(monkeypatch, path, sources):
    args = SimpleNamespace(prefix="SGK", notebook=None, inputs=[str(path)], merge_as=None,
                           dry_run=False, no_wait=False, wait_timeout=10)
    monkeypatch.setattr(upload_sources, "parse_args", lambda: args)
    monkeypatch.setattr(upload_sources, "resolve_notebook", lambda _: "notebook")
    async def log(_):
        pass
    monkeypatch.setattr(upload_sources.common, "log_active_notebook", log)
    monkeypatch.setattr(upload_sources.NotebookLMClient, "from_storage", lambda: _Client(sources))
    asyncio.run(upload_sources.main())


def test_upload_waits_and_skips_existing_tag(monkeypatch, tmp_path):
    path = tmp_path / "Nội Tiết.md"
    path.write_text("Sách", encoding="utf-8")
    sources = _Sources([])
    _run_upload(monkeypatch, path, sources)
    assert sources.calls[0]["wait"] is True
    assert sources.entries[0].title == "[SGK] Nội Tiết"
    _run_upload(monkeypatch, path, sources)
    assert len(sources.calls) == 1


def test_upload_reports_unconfirmed_title_and_blocks_duplicate(monkeypatch, tmp_path):
    path = tmp_path / "Sách.md"
    path.write_text("Sách", encoding="utf-8")
    sources = _Sources([], rename_works=False)
    with pytest.raises(SystemExit) as first:
        _run_upload(monkeypatch, path, sources)
    assert first.value.code == 1
    with pytest.raises(SystemExit) as second:
        _run_upload(monkeypatch, path, sources)
    assert second.value.code == 1
    assert len(sources.calls) == 1


def test_collect_rejects_wrong_format_and_accepts_markdown(tmp_path):
    wrong = tmp_path / "slide.pdf"
    wrong.write_text("không phải Markdown", encoding="utf-8")
    good = tmp_path / "Đái tháo đường.md"
    good.write_text("Nội dung", encoding="utf-8")
    assert upload_sources.collect([str(wrong), str(good)], "[SGK]") == [good]


def test_source_names_normalize_unicode(tmp_path):
    import unicodedata
    nfd = unicodedata.normalize("NFD", "Nội Tiết.md")
    assert upload_sources.source_name(tmp_path / nfd) == "Nội Tiết"
    assert upload_sources._source_name_key("[SGK] " + nfd[:-3]) == upload_sources._source_name_key("[SGK] Nội Tiết")


def test_split_note_preserves_order_and_limits_length():
    import unicodedata
    from src.notebook.ask_notebook import _split_note
    note = unicodedata.normalize("NFD", ("Nội Tiết có triệu chứng. " * 100) + "Kết thúc")
    parts = _split_note(note, max_chars=1000)
    assert len(parts) > 1
    assert all(0 < len(part) <= 1000 for part in parts)
    assert "".join(parts) == unicodedata.normalize("NFC", note)


def test_split_note_handles_single_very_long_word():
    from src.notebook.ask_notebook import _split_note
    parts = _split_note("x" * 2100)
    assert list(map(len, parts)) == [1000, 1000, 100]
    assert "".join(parts) == "x" * 2100


def test_transcript_interruption_returns_130(monkeypatch, tmp_path):
    from src.ingest.transcripts import groq_stt, transcript_utils
    monkeypatch.setenv("GROQ_API_KEYS", "dummy")
    monkeypatch.setattr(groq_stt, "GroqSTT", lambda *a, **k: object())
    monkeypatch.setattr(transcript_utils, "cookie_args", lambda *a: [])
    monkeypatch.setattr(transcript_utils, "fetch_metadata", lambda *a: {"id": "x", "title": "Video", "duration": 1, "url": "https://example.invalid"})
    def interrupt(*args):
        raise KeyboardInterrupt
    monkeypatch.setattr(get_medical_transcript, "process_video", interrupt)
    args = SimpleNamespace(cookies=None, browser=None, no_clean=True, slides=None,
                           audio=None, url="https://example.invalid", out=str(tmp_path))
    assert get_medical_transcript.run_groq_backend(args) == 130


def _mock_note_client(monkeypatch, answers):
    from contextlib import asynccontextmanager
    from src.notebook import ask_notebook
    source = SimpleNamespace(id="source", title="[SGK] Sách")
    class Sources:
        async def list(self, *args, **kwargs):
            return [source]
    @asynccontextmanager
    async def client(**kwargs):
        yield SimpleNamespace(sources=Sources())
    async def log(_):
        pass
    prompts = []
    async def ask(_client, _notebook, prompt, _ids):
        prompts.append(prompt)
        text = answers.pop(0)
        return SimpleNamespace(answer=text) if text is not None else None
    monkeypatch.setattr(ask_notebook, "resolve_notebook", lambda _: "nb")
    monkeypatch.setattr(ask_notebook.common, "log_active_notebook", log)
    monkeypatch.setattr(ask_notebook.common, "notebooklm_client", client)
    monkeypatch.setattr(ask_notebook, "ask_sources", ask)
    return prompts


def _note_args(tmp_path):
    note = tmp_path / "note.md"
    note.write_text("Nội Tiết " * 180, encoding="utf-8")
    return SimpleNamespace(notebook=None, note=str(note), mode="kiemtra_note", lesson="Nội Tiết",
                           plain=False, timeout=30, match=None, new=False, keep_citations=False,
                           out=str(tmp_path / "ket-qua.md"))


def test_note_chunks_are_requested_and_saved_in_order(monkeypatch, tmp_path):
    from src.notebook import ask_notebook
    prompts = _mock_note_client(monkeypatch, ["Kết quả đầu", "Kết quả cuối"])
    args = _note_args(tmp_path)
    asyncio.run(ask_notebook.run(args))
    text = Path(args.out).read_text(encoding="utf-8")
    assert len(prompts) == 2
    assert text.index("Kết quả đầu") < text.index("Kết quả cuối")
    assert "Phần 1/2" in text and "Phần 2/2" in text


def test_note_failure_saves_incomplete_separately_without_overwriting(monkeypatch, tmp_path):
    from src.notebook import ask_notebook
    args = _note_args(tmp_path)
    _mock_note_client(monkeypatch, ["Kết quả đầu", None])
    with pytest.raises(SystemExit):
        asyncio.run(ask_notebook.run(args))
    assert not Path(args.out).exists()
    partial = Path(args.out).with_suffix(".chua-hoan-thanh.md")
    original = partial.read_text(encoding="utf-8")
    assert "1/2" in original and "Kết quả đầu" in original
    _mock_note_client(monkeypatch, ["Không thay thế", None])
    with pytest.raises(SystemExit):
        asyncio.run(ask_notebook.run(args))
    assert partial.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("kind", ["empty", "wrong_format"])
def test_slide_cli_rejects_empty_and_wrong_format(monkeypatch, tmp_path, kind):
    import sys
    from src.ingest import slides_to_md
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    monkeypatch.setattr(slides_to_md.genai, "Client", lambda **kwargs: object())
    entry = tmp_path
    if kind == "wrong_format":
        entry = tmp_path / "không phải slide.txt"
        entry.write_text("test", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["slides_to_md", str(entry), "-o", str(tmp_path / "out")])
    with pytest.raises(SystemExit, match="Không thấy file slide"):
        slides_to_md.main()
    assert not (tmp_path / "out").exists()


def test_slide_gemini_504_tries_configured_next_model():
    from src.ingest.slides_to_md import Describer
    calls = []
    def generate_content(*, model, **kwargs):
        calls.append(model)
        if model == "first":
            raise RuntimeError("504 DEADLINE_EXCEEDED")
        return SimpleNamespace(text='{"title": "Slide", "content": "Nội dung"}')
    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    result = Describer(client, ["first", "second"]).describe(b"image", "")
    assert calls == ["first", "second"]
    assert result == {"title": "Slide", "content": "Nội dung"}


def test_slide_outputs_are_not_rewritten_on_identical_rerun(tmp_path):
    import json
    from src.ingest.slides_to_md import build_outputs
    cache = tmp_path / ".cache"
    cache.mkdir()
    (cache / "001.json").write_text(json.dumps({"title": "Da", "content": "Nội dung", "image": "1.webp"}, ensure_ascii=False), encoding="utf-8")
    build_outputs(tmp_path, "Cấu tạo da", "da.pdf", 1, "wiki")
    files = sorted(tmp_path.glob("*.md"))
    before = [(p.name, p.stat().st_mtime_ns, p.read_text(encoding="utf-8")) for p in files]
    build_outputs(tmp_path, "Cấu tạo da", "da.pdf", 1, "wiki")
    after = [(p.name, p.stat().st_mtime_ns, p.read_text(encoding="utf-8")) for p in sorted(tmp_path.glob("*.md"))]
    assert len(before) == 2
    assert after == before


def test_transcript_reports_private_video_failure(monkeypatch, tmp_path):
    from src.ingest.transcripts import groq_stt, transcript_utils
    monkeypatch.setenv("GROQ_API_KEYS", "dummy")
    monkeypatch.setattr(groq_stt, "GroqSTT", lambda *a, **k: object())
    monkeypatch.setattr(transcript_utils, "cookie_args", lambda *a: [])
    def fail(*args):
        raise transcript_utils.PipelineError("Private video")
    monkeypatch.setattr(transcript_utils, "fetch_metadata", fail)
    args = SimpleNamespace(cookies=None, browser=None, no_clean=True, slides=None,
                           audio=None, url="https://example.invalid", out=str(tmp_path))
    with pytest.raises(SystemExit, match="Private video"):
        get_medical_transcript.run_groq_backend(args)


def test_split_note_preserves_newlines_and_spaces():
    from src.notebook.ask_notebook import _split_note
    note = ("  Nội Tiết\n\nĐái tháo đường\n" * 100) + "  Kết thúc\n"
    assert "".join(_split_note(note)) == note


def test_slide_image_rerun_reuses_identical_file_and_preserves_different_file(tmp_path):
    from PIL import Image
    from src.ingest.slides_to_md import _store_slide_image
    path = tmp_path / "slide.webp"
    first = Image.new("RGB", (5, 5), "white")
    data = _store_slide_image(path, first)
    modified = path.stat().st_mtime_ns
    assert _store_slide_image(path, first) == data
    assert path.stat().st_mtime_ns == modified
    with pytest.raises(FileExistsError):
        _store_slide_image(path, Image.new("RGB", (5, 5), "black"))
    assert path.read_bytes() == data


@pytest.mark.parametrize(("value", "slug", "label"), [
    ("Nội Tiết", "noi-tiet", "Nội Tiết"),
    ("Đái tháo đường", "dai-thao-duong", "Đái tháo đường"),
    ("Tim mạch", "tim-mach", "Tim mạch"),
    ("noi-tiet", "noi-tiet", "Noi Tiet"),
])
@pytest.mark.parametrize("kind", ["ask", "check"])
def test_lesson_names_keep_display_and_use_slug(monkeypatch, tmp_path, value, slug, label, kind):
    note = tmp_path / "note.md"
    note.write_text("Nội dung", encoding="utf-8")
    monkeypatch.setattr(menu_nguon_gv.m, "clear", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.m, "pause", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.m, "need_uv", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "need_id", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "ask", lambda _: value)
    monkeypatch.setattr(menu_nguon_gv.m, "out_root", lambda: tmp_path)
    monkeypatch.setattr(menu_nguon_gv, "pick_mode", lambda: "sach")
    monkeypatch.setattr(menu_nguon_gv.common, "prompt_dropped_paths", lambda *a: [note])
    run = Mock()
    monkeypatch.setattr(menu_nguon_gv.m, "exec_uv", run)
    (menu_nguon_gv.do_ask if kind == "ask" else menu_nguon_gv.do_check_note)()
    args = run.call_args.args
    assert args[2] == label
    assert Path(args[args.index("-o") + 1]).name.startswith(slug + " ")


@pytest.mark.parametrize("raises", [False, True])
def test_teacher_menu_waits_after_cancel_or_error(monkeypatch, raises):
    answers = iter(["1", "0"])
    monkeypatch.setattr(menu_nguon_gv.ui, "choice", lambda *_args: next(answers))
    monkeypatch.setattr(menu_nguon_gv.m, "clear", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.ui, "render_menu", lambda *a, **k: None)
    monkeypatch.setattr(menu_nguon_gv.m, "id_short", lambda: "test")
    monkeypatch.setattr(menu_nguon_gv, "has_key", lambda: False)
    def handler():
        if raises:
            raise ValueError("test")
    monkeypatch.setattr(menu_nguon_gv, "do_transcript", handler)
    wait = Mock()
    monkeypatch.setattr(menu_nguon_gv.common, "wait_for_menu", wait)
    menu_nguon_gv.main_menu()
    wait.assert_called_once_with()


def test_teacher_menu_key_item_waits_once(monkeypatch):
    answers = iter(["9", "0"])
    monkeypatch.setattr(menu_nguon_gv.ui, "choice", lambda *_args: next(answers))
    monkeypatch.setattr(menu_nguon_gv.m, "clear", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.ui, "render_menu", lambda *a, **k: None)
    monkeypatch.setattr(menu_nguon_gv.m, "id_short", lambda: "test")
    monkeypatch.setattr(menu_nguon_gv, "has_key", lambda: False)
    set_key = Mock()
    wait = Mock()
    monkeypatch.setattr(menu_nguon_gv.m, "md_set_key", set_key)
    monkeypatch.setattr(menu_nguon_gv.common, "wait_for_menu", wait)
    menu_nguon_gv.main_menu()
    set_key.assert_called_once_with(pause_on_success=False)
    wait.assert_called_once_with()


def test_ask_does_not_report_file_after_subprocess_failure(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(menu_nguon_gv.m, "clear", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.m, "need_uv", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "need_id", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "ask", lambda _: "Nội Tiết")
    monkeypatch.setattr(menu_nguon_gv.m, "out_root", lambda: tmp_path)
    monkeypatch.setattr(menu_nguon_gv, "pick_mode", lambda: "sach")
    monkeypatch.setattr(menu_nguon_gv.m, "exec_uv", lambda *a, **k: 1)
    menu_nguon_gv.do_ask()
    assert "File:" not in capsys.readouterr().out


def test_transcript_resumes_cached_whisper_chunks(monkeypatch, tmp_path):
    import json
    from src.ingest.transcripts import transcript_utils as tu
    audio = tmp_path / "audio"
    chunks = tmp_path / "chunks"
    raw = tmp_path / "raw"
    monkeypatch.setattr(tu, "AUDIO_DIR", audio)
    monkeypatch.setattr(tu, "CHUNK_DIR", chunks)
    monkeypatch.setattr(tu, "RAW_DIR", raw)
    monkeypatch.setattr(tu, "download_audio", Mock(side_effect=AssertionError("không tải lại")))
    monkeypatch.setattr(tu, "compress_and_split", Mock(side_effect=AssertionError("không cắt lại")))
    monkeypatch.setattr(get_medical_transcript, "stt_prompt", lambda _: "")
    video_id = "cached"
    audio_dir = audio / video_id
    cache_dir = chunks / video_id
    audio_dir.mkdir(parents=True)
    cache_dir.mkdir(parents=True)
    (audio_dir / "chunk_000.mp3").write_bytes(b"first")
    (audio_dir / "chunk_001.mp3").write_bytes(b"second")
    (cache_dir / "manifest.json").write_text(json.dumps({"chunks": [["chunk_000.mp3", 10], ["chunk_001.mp3", 10]]}), encoding="utf-8")
    cached = {"segments": [], "text": "Đã có", "model": "test"}
    first_cache = cache_dir / "chunk_000.json"
    first_cache.write_text(json.dumps(cached, ensure_ascii=False), encoding="utf-8")
    original = first_cache.read_bytes()
    stt = SimpleNamespace(transcribe_file=Mock(return_value={"segments": [], "text": "Tiếp theo", "model": "test"}))
    meta = {"id": video_id, "title": "Bài học", "url": "https://example.invalid", "duration": 20}
    args = SimpleNamespace(upgrade_stt=False, lang="vi", max_wait=1)
    result = get_medical_transcript.stt_groq(meta, args, stt, [])
    assert stt.transcribe_file.call_count == 1
    assert stt.transcribe_file.call_args.args[0].name == "chunk_001.mp3"
    assert first_cache.read_bytes() == original
    assert result["raw_text"] == "Đã có Tiếp theo"
    assert json.loads((raw / "cached.json").read_text(encoding="utf-8"))["raw_text"] == result["raw_text"]


def test_main_menu_avoids_double_pause_for_teacher_submenu_failure(monkeypatch):
    import menu
    answers = iter(["6", "0"])
    monkeypatch.setattr(menu.ui, "choice", lambda *_args: next(answers))
    monkeypatch.setattr(menu, "clear", lambda: None)
    monkeypatch.setattr(menu.ui, "render_menu", lambda *a, **k: None)
    monkeypatch.setattr(menu, "id_short", lambda: "test")
    monkeypatch.setattr(menu, "ocr_ready", lambda: False)
    monkeypatch.setattr(menu, "has_key", lambda: False)
    monkeypatch.setattr(menu.common, "get_notebook_name", lambda: "test")
    run = Mock(return_value=1)
    wait = Mock()
    monkeypatch.setattr(menu, "exec_uv", run)
    monkeypatch.setattr(menu.common, "wait_for_menu", wait)
    menu.main_menu()
    run.assert_called_once_with("src/menus/menu_nguon_gv.py", pause_on_error=False)
    wait.assert_called_once_with()


def test_slide_cache_write_is_atomic_on_replace_failure(monkeypatch, tmp_path):
    from src.ingest import slides_to_md
    target = tmp_path / "001.json"
    target.write_text('{"original": true}', encoding="utf-8")
    monkeypatch.setattr(slides_to_md.os, "replace", Mock(side_effect=OSError("lỗi thử")))
    with pytest.raises(OSError):
        slides_to_md._write_slide_cache(target, {"content": "Nội dung"})
    assert target.read_text(encoding="utf-8") == '{"original": true}'
    assert list(tmp_path.iterdir()) == [target]


def test_slide_resume_rejects_corrupt_checkpoint_without_overwrite(monkeypatch, tmp_path):
    from src.ingest import slides_to_md
    class Doc:
        def __enter__(self):
            return self
        def __len__(self):
            return 1
        def __exit__(self, *args):
            return False
    monkeypatch.setattr(slides_to_md, "open_pdf", lambda path: Doc())
    source = tmp_path / "slide.pdf"
    source.touch()
    cache = tmp_path / "out" / "slide" / ".cache"
    cache.mkdir(parents=True)
    corrupt = cache / "001.json"
    corrupt.write_text("{", encoding="utf-8")
    (cache.parent / "slide-001.webp").write_bytes(b"old image")
    with pytest.raises(RuntimeError, match="Checkpoint slide không đọc được"):
        slides_to_md._convert_slide(source, tmp_path / "out", None, SimpleNamespace(delay=0, img_style="wiki"))
    assert corrupt.read_text(encoding="utf-8") == "{"
    assert (cache.parent / "slide-001.webp").read_bytes() == b"old image"


@pytest.mark.parametrize("kind", ["ask", "check"])
def test_teacher_menu_preserves_existing_output(monkeypatch, tmp_path, kind):
    note = tmp_path / "note.md"
    note.write_text("Nội dung", encoding="utf-8")
    out = tmp_path / "hoi_nguon"
    out.mkdir()
    target = out / ("noi-tiet (sach).md" if kind == "ask" else "noi-tiet (kiem tra note).md")
    target.write_text("Kết quả cũ", encoding="utf-8")
    monkeypatch.setattr(menu_nguon_gv.m, "clear", lambda: None)
    monkeypatch.setattr(menu_nguon_gv.m, "need_uv", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "need_id", lambda: True)
    monkeypatch.setattr(menu_nguon_gv.m, "ask", lambda _: "Nội Tiết")
    monkeypatch.setattr(menu_nguon_gv.m, "out_root", lambda: tmp_path)
    monkeypatch.setattr(menu_nguon_gv, "pick_mode", lambda: "sach")
    monkeypatch.setattr(menu_nguon_gv.common, "prompt_dropped_paths", lambda *a: [note])
    run = Mock()
    monkeypatch.setattr(menu_nguon_gv.m, "exec_uv", run)
    (menu_nguon_gv.do_ask if kind == "ask" else menu_nguon_gv.do_check_note)()
    run.assert_not_called()
    assert target.read_text(encoding="utf-8") == "Kết quả cũ"
