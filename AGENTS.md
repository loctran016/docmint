## 1. Repository Scope

This repository is an independent project.

- Follow this file and any applicable instructions within the active project scope.
- Keep work within the requested scope. Do not assume instructions from unrelated projects or parent directories apply here.
- Preserve the existing architecture, project structure, and behavior unless the task explicitly requires a change. Prefer minimal, targeted changes over unnecessary refactoring.
- Never claim a command, test, or verification succeeded unless it was actually run and its result checked.
- Run Python from the repository root with `uv run ...` (Python 3.11+). Use `pathlib.Path` and preserve compatibility with WSL/Linux and Windows.

## 2. Protected Submodule: `benh_an_sv/`

`benh_an_sv/` is an independent Git submodule with its own workflow and instructions.

**Default policy: DO NOT ACCESS.**

Unless the user explicitly requests work involving `benh_an_sv/`:

- Do not enter or inspect the submodule.
- Do not read any files inside it, including its `AGENTS.md` or skill files.
- Do not scan, search, index, analyze, or execute anything inside it.
- Do not create, modify, delete, move, rename, or overwrite anything inside it.
- Do not delegate work that requires access to it.
- Do not treat it as part of this project's implementation or testing workflow.

Access it only when the user explicitly authorizes a task involving it, and stay within the authorized scope.

## 3. Terra–Luna Coordination

### Terra — Main Agent

- Owns task planning, implementation, testing, and final reporting.
- Evaluates and verifies all findings from Luna.
- Retains responsibility for all final decisions and deliverables.

### Luna — Subagent

- Use the native Codex custom subagent named `luna`.
- Focus on independent investigation, bug analysis, risk assessment, and code review.
- Do not implement changes or modify repository files.
- Report concrete evidence, severity, affected files, and recommended corrections.
- Clearly distinguish confirmed defects from potential risks.

### Delegation Policy

- Delegate only when independent analysis is useful; do not invoke Luna for trivial or obvious changes.
- Give Luna a narrow scope and clearly defined expected output.
- Avoid duplicate repository scans, repeated file reads, and unnecessary tool calls.
- Never delegate work requiring access to `benh_an_sv/` without explicit user authorization.

### Workflow

1. Terra investigates the task and creates an implementation plan.
2. Luna independently investigates when appropriate.
3. Terra implements the changes.
4. Luna reviews meaningful changes when appropriate.
5. Terra verifies the findings, runs relevant tests, and resolves remaining issues.
6. Terra reports actual changes, verification results, and known limitations.

**Final authority:** Terra owns implementation and final decisions. Luna provides independent analysis and recommendations.

## 4. Data Safety

- User data is stored in `workspace/`, `.cache/`, and legacy data directories such as `output_md/`, `input_pdfs/`, `output_ocr/`, `ket_qua/`, `transcripts/`, `slides_out/`, and `giang_out/`. Read only what is needed; avoid bulk scans or indexing of large files.
- Do not modify, move, rename, or delete data in these locations unless the user explicitly requests it. If a requested change affects these files, first identify the exact files, actions, and reasons, then wait for the user's approval. Before changing them, back up the originals and add a one-line entry to `docs/DATA_CHANGES.md` (outside `workspace/`) with timestamp, paths, action, reason, and backup location. Mention the data change in the final report.
- These directories are generally ignored by Git. Do not assume Git can restore them.
- Keep `workspace/`, `.cache/`, `.env`, `.menu_settings.json`, and `tessdata/` in `.gitignore`.

## 5. Paths, Project Layout, and Execution

- `src/core/common.py` defines the canonical `ROOT_DIR`, `CONFIG_DIR`, and `WORKSPACE_DIR`. `ROOT_DIR = Path(__file__).resolve().parents[2]`. Configuration defaults belong under `config/`; data and output defaults belong under `workspace/`.
- Every script under `src/` must run from the repository root in both forms: `uv run src/<area>/<script>.py` and `uv run -m src.<area>.<module>`. Every package under `src/` must contain `__init__.py`. Use package imports such as `from src.core import common`. A directly executed script must add the repository root to `sys.path` safely.
- Preserve all menu handlers and the existing 22-item layout across 4 groups. The main menu runs `src/menus/menu_nguon_gv.py` and `src/menus/menu_bien_tap.py`. Menu subprocesses must use paths under `src/`; configuration paths must use `config/...`.
- After every interactive CLI menu item finishes, whether successfully or with an error, call `wait_for_menu()` to return to the main loop and keep the terminal open. The required exception is `src/ingest/process_book.py`.
- CI and other automated scripts, including `process_book.py`, must be fully non-interactive, must not call `input()`, and must return appropriate exit codes for GitHub Actions.
- GitHub Actions should call scripts under `src/notebook/`, `src/ingest/`, or `src/llm/`. Lesson lists belong in `config/*.txt`; generated output and checkpoints belong in `workspace/`. `.github/scripts/nlm_report.py` must read and write output paths in `workspace/`.

## 6. Implementation Conventions

- Any feature that reads, extracts, or uploads PDFs must use the shared helpers in `src/core/pdf_utils.py` (or `common.py`). Do not add separate PDF-opening or reading logic using `fitz.open`, `PdfReader`, or equivalent APIs.
- Prefix private/internal functions with `_`. Do not use `except BaseException` in new or refactored code. Catch specific exceptions, or catch `Exception` only when there is a clear reason and handling strategy. Fix existing violations only when relevant to the task; do not broaden the scope unnecessarily.
- New or refactored JSON writes must be atomic: write to a temporary file, then replace the destination with `os.replace()`. If this behavior is shared, place the helper in `src/core/common.py`.
- User-facing strings must be in Vietnamese.
- Any slug, filename, or directory name derived from Vietnamese text must use the shared `slugify_vi` helper in `src/core/quality_check.py`. Do not add another slugifier or strip diacritics with a regex. Preserve Vietnamese diacritics in display names as entered; infer a display name from a slug only when the input itself is an unaccented slug.
- Normalize Unicode to NFC before comparing or storing strings. Read and write text as UTF-8; write JSON with `ensure_ascii=False`.
- Do not interpolate Vietnamese text into shell commands. Use `pathlib.Path` or argument lists and quote arguments correctly.
- Any keyboard input flow using Python `input()`/`read` must preserve readline support, surrogate handling, and UTF-8 stdin/stdout/stderr configuration, following the existing `cau_hoi_llm.py`/`exam_solver.py` patterns. Bash/WSL scripts must use `read -e -r` and a UTF-8 locale (`LC_ALL=C.UTF-8`).
- When adding or changing a flow that accepts a subject, topic, or lesson name, add or update regression tests with at least these cases: `Nội Tiết` → `noi-tiet` (display `Nội Tiết`); `Đái tháo đường` → `dai-thao-duong`; `Tim mạch` → `tim-mach`; slug `noi-tiet` remains `noi-tiet` and has default label `Noi Tiet`.
- Before fixing Vietnamese text handling in one menu item, review related usages across the repository (for example, `slugify`, `input(`, and `read -`) so equivalent flows remain consistent.

## 7. Business Rules to Preserve

- PDF-to-Markdown must use incremental page processing and resumable state under `workspace/output_md/.pages/`.
- Editing outputs belong under `workspace/ket_qua/{giang_bai,raw,polished}/`.
- Preserve source prefixes `[SGK]`, `[GV]`, and `[SLIDE]`, along with Obsidian YAML and citation behavior.
- Do not rerun migrations or validation against existing JSON files in `workspace/ket_qua/giai_de/`.
- Exam/bank export is allowed only after `validate_exam_data` succeeds. If validation fails, write no output files. Preserve current provider routing, cache formats, batching/retry behavior, and `verified`/`conflict`/`ai_only` audit states.

## 8. Prompts and LLM Behavior

- Canonical prompts live in `config/prompts/*.md`. The loader is `src/core/prompts.py`; call prompts through `render_prompt(name, **kwargs)`.
- Do not hard-code system prompts, user prompt templates, formatting instructions, or multiline LLM instructions in Python.
- Use `$variable_name` or `${variable_name}` for dynamic values. Do not use Python `.format()` on prompts containing raw JSON braces. Preserve Markdown caching, placeholder checks, `FileNotFoundError` for a missing prompt, and `ValueError` for a missing variable.
- Preserve JSON schemas, medical instructions, provider routing, and control flow unless the task explicitly requests a change. `GeminiExecutor` in `src/core/ai_client.py` executes Gemini API calls. Groq is used only in existing fallback or other established flows.
- Read `docs/HUONG_DAN_PROMPT.md` before adding or renaming a prompt.
- After prompt changes, run relevant checks, including `uv run python -m compileall -q src`, a prompt import smoke check, and related tests.

## 9. Exam Solver Routing and Pipeline

- Text provider order: DeepSeek → Gemini API → Gemini Web. Image provider order: Gemini API → Gemini Web. `--backend web` forces Gemini Web for both text and images. Gemini API uses `GeminiExecutor` in `src/core/ai_client.py`; Gemini Web uses `GeminiWebEngine` in `src/core/llm_router.py` via `gemini-webapi`. Preserve current routing; “Gemini solves the exam” does not necessarily mean Gemini Flash.
- Preserve the current CLI options: `--in`, `--out`, `--subject`, `--formula-mode` (`calc_only|all|off`), `--yes`, `--web-model`, `--web-gem`, `--force`, `--backend` (`auto|web`), and `--verbose`. Default input is `workspace/de_thi/`.
- Resolve the subject before Step 1 from `--subject`, the parent directory `workspace/de_thi/<subject>/`, or a subject slug inferred from the first-page title.
- Actual pipeline order: parse the PDF with PyMuPDF through the existing preprocessing/routing; optionally have Gemini Flash review parse results in batches of at most 30 questions (with cache) before the confirmation gate; then NotebookLM performs Steps 2 and 3; finally the LLM router performs Steps 4 and 5. The 30-question batch applies only to Gemini Flash parse review, not NotebookLM.
- **Step 1:** Parse and classify Image (group 8), Long/Clinical (group 7, or a stem of at least 30 words / clinical case), and Short (hint_group 1–6).
- **Step 2:** Classify subjects only for Short questions; do not answer them. Send at most 10 Short questions per NotebookLM message, each with `id`, `stem`, and `options`. Cache in `_step2_grouped.json`. For questions NotebookLM does not classify, fall back to `hint_group`, or group 4 if the hint is invalid. Preserve the group 1–8 distribution output.
- **Gate before Step 3:** When the Step 3 cache is incomplete, ask for confirmation before retrieval. `--yes` skips this confirmation gate. Access NotebookLM through `NotebookLMClient.from_storage()` via `common.notebooklm_client()` and `common.read_notebook_id()`; do not create another NotebookLM authentication flow.
- **Step 3:** Retrieve theory for each Short and Long/Clinical question individually, one request per question. Do not retrieve image questions or batch Step 3 questions. Store `rag_by_id` in `_step3_rag.json`. On quota/rate-limit errors, save and report progress, then offer to wait 60 seconds and retry or stop. This quota prompt remains interactive even with `--yes`; if input is unavailable or EOF occurs, stop.
- **Step 4:** Solve in batches of 8 Short questions, 4 Long questions, and at most 2 image questions sharing one image. Preserve `_step4_batches.json`, batch hashing, and cache validation. A batch of 10 applies only to Step 2, not answer generation.
- **Step 5:** Python audits by comparing `answer` with `raw_key`, assigning `verified`, `conflict`, or `ai_only`. Run `validate_exam_data` before exporting. Export `<exam_id>.json`, `bank.json`, and `exams-manifest.json` under the subject directory in `workspace/ket_qua/giai_de/`, including assets for image questions. Never export if validation fails.
