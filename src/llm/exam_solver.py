#!/usr/bin/env python3
"""5-step medical exam solving pipeline for Isolde Full-page Quiz JSON."""
from __future__ import annotations

import argparse
import asyncio
import faulthandler
import hashlib
import inspect
import json
import os
import re
import shutil
import signal
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    import readline  # noqa: F401  (giúp input() sửa dòng đúng theo UTF-8)
except ImportError:
    pass

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

faulthandler.enable()
if hasattr(signal, "SIGUSR1"):
    try:
        faulthandler.register(signal.SIGUSR1)
    except (AttributeError, RuntimeError):
        pass

from src.core import common
from src.core.ai_client import extract_clean_json, parse_list, priority_exam_models
from src.core.llm_router import LLMRouter
from src.core.prompts import render_prompt
from src.llm.exam_preprocessor import (
    QuestionItem,
    configure_formula_mode,
    detect_subject_slug,
    detect_subject_label,
    preprocess_pdf,
    route_and_batch,
    slugify_vi,
)
from src.core.quality_check import (
    clean_exam_strings,
    clean_exam_text,
    normalize_nfc,
    validate_exam_data,
)
from src.llm.exam_logging import (
    ExamFileLogger,
    activate_logger,
    cache_write_lock,
    current_logger,
    log_print,
    restore_logger,
    terminal_prompt,
)

print = log_print


def _print_status(detail: str, status: str) -> None:
    logger = current_logger()
    if logger is None:
        print(detail, flush=True)
        return
    logger.write(f"{detail}\n", update_status=False)
    logger.status(status)


DEFAULT_INPUT = common.DE_THI_DIR
DEFAULT_OUTPUT = common.GIAI_DE_DIR
DEFAULT_IMG_DIR = common.EXAM_IMG_DIR
DEFAULT_CACHE_DIR = common.EXAM_CACHE_DIR
GROUP_NAMES = {
    1: "Giải phẫu",
    2: "Giải phẫu bệnh",
    3: "Mô phôi",
    4: "Sinh lý",
    5: "Sinh lý bệnh",
    6: "Dược lý",
    7: "Lâm sàng (Câu dài)",
    8: "Hình ảnh",
}
STEP2_CLASSIFY_BATCH_SIZE = 10
NOTEBOOK_RATE_LIMIT_WAIT_SECONDS = 15 * 60


class NotebookStop(Exception):
    """Dừng luồng NotebookLM khi rate limit vẫn còn sau lần chờ."""


_TRUTHY = {"1", "true", "yes", "y", "on", "bật", "bat"}
_DEEPSEEK_ENV_NAMES = ("DEEPSEEK_giai_de", "DEEPSEEK_GIAI_DE", "deepseek_giai_de")
_DEEPSEEK_KEY_VARS = ("DEEPSEEK_API_KEYS", "DEEPSEEK_API_KEY")


def _deepseek_enabled() -> bool:
    """DEEPSEEK_giai_de (mặc định false): true mới cho phép DeepSeek giải đề."""
    for name in _DEEPSEEK_ENV_NAMES:
        value = os.getenv(name)
        if value is not None:
            return value.strip().lower() in _TRUTHY
    return False


def _configure_deepseek() -> bool:
    """Khi tắt: gỡ key DeepSeek khỏi môi trường để router không thể chọn DS."""
    enabled = _deepseek_enabled()
    if not enabled:
        # Đặt chuỗi rỗng (không pop) để load_dotenv(override=False) về sau
        # không nạp lại key từ .env.
        for var in _DEEPSEEK_KEY_VARS:
            os.environ[var] = ""
    print(
        f"DeepSeek giải đề (DEEPSEEK_giai_de): {'BẬT' if enabled else 'TẮT'}",
        flush=True,
    )
    return enabled


def _make_router(web_model: str, web_gem: str, allow_deepseek: bool) -> LLMRouter:
    kwargs: dict[str, Any] = {"web_model": web_model, "web_gem": web_gem}
    if "allow_deepseek" in inspect.signature(LLMRouter.__init__).parameters:
        kwargs["allow_deepseek"] = allow_deepseek
    router = LLMRouter(**kwargs)
    if not allow_deepseek and hasattr(router, "deepseek_keys"):
        # LLMRouter.__init__ gọi load_project_env(override=True) nên key trong
        # .env được nạp lại; gỡ chúng khỏi router sau khi khởi tạo.
        router.deepseek_keys = []
    return router


def _load_dotenv_best_effort() -> None:
    """Nạp .env (nếu có python-dotenv) để đọc DEEPSEEK_giai_de, GEMINI_API_KEY..."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    env_path = Path(common.REPO_ROOT) / ".env"
    if env_path.is_file():
        load_dotenv(env_path, override=False)


def _q_hash(q: QuestionItem) -> str:
    return _json_hash(
        {"stem": q.stem, "options": q.options, "note": q.student_note}
    )[:16]


def _cache_entry_valid(q: QuestionItem, hash_by_id: dict[str, Any]) -> bool:
    """Cache theo id chỉ dùng được khi nội dung câu không đổi.

    Cache cũ (chưa có hash): chỉ tin nếu câu chưa bị review/quy tắc sửa.
    """
    stored = hash_by_id.get(q.id)
    if stored is not None:
        return str(stored) == _q_hash(q)
    return not getattr(q, "reviewed", False)


def _fix_surrogates(text: str) -> str:
    if not re.search(r"[\ud800-\udfff]", text):
        return text
    try:
        return text.encode("utf-8", "surrogateescape").decode("utf-8")
    except UnicodeDecodeError:
        text = re.sub(r"[\ud800-\udfff]", "", text)
        return unicodedata.normalize("NFC", text)


def prompt_input(msg: str) -> str:
    logger = current_logger()
    if logger is not None:
        logger.write(msg, update_status=False)
        terminal_prompt(msg)
    else:
        print(msg, end="", flush=True)
    try:
        answer = input()
    except EOFError:
        if logger is not None:
            logger.write("\n", update_status=False)
        raise
    if logger is not None:
        logger.write("\n", update_status=False)
    return _fix_surrogates(answer)


def _strict_null(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value or value.upper() in {"N/A", "NA", "NULL"}:
            return None
        return value
    return value


def _normalized_status(value: Any) -> str:
    status = str(value or "").strip().lower()
    return status if status in {"verified", "conflict", "ai_only", "ai_low"} else "ai_only"


def _json_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _valid_batch_cache(entry: Any, subbatch: dict[str, Any]) -> bool:
    if not isinstance(entry, dict) or entry.get("error"):
        return False
    results = entry.get("results")
    if not isinstance(results, list) or not results:
        return False
    expected_ids = {str(q["id"]) for q in subbatch["questions"]}
    got = {str(item.get("id")) for item in results if isinstance(item, dict)}
    if not expected_ids.issubset(got):
        return False
    return all(
        isinstance(item, dict)
        and item.get("answer") is not None
        and str(item.get("answer")).strip() not in {"", "N/A", "NULL"}
        for item in results
        if str(item.get("id")) in expected_ids
    )


def _atomic_json_write(
    path: Path,
    data: Any,
    *,
    merge_existing: bool = True,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    data = normalize_nfc(data)
    with cache_write_lock(path):
        if merge_existing and isinstance(data, dict) and path.is_file():
            current = _load_json(path)
            if (
                current.get("source_hash") == data.get("source_hash")
                and data.get("source_hash")
            ):
                for key in ("batches", "group_by_id", "rag_by_id", "hash_by_id"):
                    old_values = current.get(key)
                    new_values = data.get(key)
                    if isinstance(old_values, dict) and isinstance(new_values, dict):
                        data[key] = {**old_values, **new_values}
        tmp_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, path)


def _backup_notebook_cache(path: Path) -> Path | None:
    if not path.is_file():
        return None
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path = path.with_name(f"{path.name}.bak.{timestamp}")
    tmp_path = backup_path.with_name(backup_path.name + ".tmp")
    shutil.copy2(path, tmp_path)
    os.replace(tmp_path, backup_path)
    return backup_path


def _resolve_cache_path(
    file_key: str | None,
    suffix: str,
    source_hash: str | None,
) -> Path:
    """Resolve a cache path scoped to one source path and content version."""
    if not file_key or not source_hash:
        raise ValueError("Cache đề thi cần file key và hash nội dung nguồn.")
    return DEFAULT_CACHE_DIR / file_key / source_hash / f"{file_key}_{suffix}.json"


def _load_json(path: Path, source_hash: str | None = None) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if source_hash and (
            not isinstance(data, dict) or data.get("source_hash") != source_hash
        ):
            return {}
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _exam_checkpoint_dir(
    file_key: str | None,
    source_hash: str | None,
) -> Path:
    if not file_key or not source_hash:
        raise ValueError("Checkpoint đề thi cần file key và hash nội dung nguồn.")
    return DEFAULT_CACHE_DIR / file_key / source_hash / "checkpoints"


def _prepare_file_cache(pdf_path: Path) -> tuple[str, str, Path]:
    file_key = common.make_file_key(pdf_path)
    source_hash = common.file_sha256(pdf_path)
    cache_dir = DEFAULT_CACHE_DIR / file_key / source_hash
    cache_dir.mkdir(parents=True, exist_ok=True)
    _atomic_json_write(
        cache_dir / "source.json",
        {"source_path": str(pdf_path.resolve()), "source_hash": source_hash},
    )
    return file_key, source_hash, cache_dir


def _is_quota_or_rate_limit(exc: BaseException) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return any(token in text for token in (
        "429",
        "quota",
        "rate limit",
        "rate-limit",
        "resource exhausted",
        "too many requests",
    ))


async def _ask_notebook_with_rate_limit_wait(
    client,
    notebook_id,
    prompt,
    *,
    label: str,
    max_retry: int = 3,
    timeout: int = 300,
):
    try:
        return await common.ask_with_retry(
            client,
            notebook_id,
            prompt,
            max_retry=max_retry,
            timeout=timeout,
            raise_on_rate_limit=True,
        )
    except common.NotebookRateLimited:
        retry_at = datetime.now().astimezone() + timedelta(
            seconds=NOTEBOOK_RATE_LIMIT_WAIT_SECONDS
        )
        print(
            f"⚠ NotebookLM bị rate limit tại {label}. Chờ 15 phút, "
            f"thử lại lúc {retry_at.strftime('%H:%M')}.",
            flush=True,
        )
        await asyncio.sleep(NOTEBOOK_RATE_LIMIT_WAIT_SECONDS)
        try:
            return await common.ask_with_retry(
                client,
                notebook_id,
                prompt,
                max_retry=max_retry,
                timeout=timeout,
                raise_on_rate_limit=True,
            )
        except common.NotebookRateLimited as exc:
            raise NotebookStop(
                f"Dừng NotebookLM tại {label}: vẫn bị rate limit sau khi chờ. "
                "Tiến độ đã được lưu; chạy lại lần sau sẽ tiếp tục từ câu/nhóm "
                "chưa hoàn tất."
            ) from exc


def _cleanup_empty_rag_once(
    file_key: str | None,
    source_hash: str | None,
    checkpoint_dir: Path | None,
) -> None:
    cache_paths = [_resolve_cache_path(file_key, "step3_rag", source_hash)]
    if checkpoint_dir is not None:
        cache_paths.append(checkpoint_dir / "notebook_rag.json")
    for cache_path in dict.fromkeys(cache_paths):
        if not cache_path.is_file():
            continue
        cache = _load_json(cache_path)
        if (
            source_hash
            and cache.get("source_hash") not in (None, source_hash)
        ):
            continue
        if cache.get("empty_rag_cleaned") is True:
            continue
        _backup_notebook_cache(cache_path)
        rag_by_id = (
            cache.get("rag_by_id")
            if isinstance(cache.get("rag_by_id"), dict)
            else {}
        )
        hash_by_id = (
            cache.get("hash_by_id")
            if isinstance(cache.get("hash_by_id"), dict)
            else {}
        )
        empty_ids = [
            str(question_id)
            for question_id, value in rag_by_id.items()
            if not str(value or "").strip()
        ]
        for question_id in empty_ids:
            rag_by_id.pop(question_id, None)
            hash_by_id.pop(question_id, None)
        cache["rag_by_id"] = rag_by_id
        cache["hash_by_id"] = hash_by_id
        cache["empty_rag_cleaned"] = True
        _atomic_json_write(cache_path, cache, merge_existing=False)
        if empty_ids:
            print(
                f"Đã dọn {len(empty_ids)} câu RAG trống: "
                f"{', '.join(empty_ids)}, sẽ trích xuất lại.",
                flush=True,
            )


def _gemini_notebook_confirmation(
    done: int,
    theory_count: int,
    image_count: int,
) -> str:
    if done == 0:
        return (
            "Tiếp tục truy xuất dữ liệu từ Gemini Notebook? "
            f"(chỉ truy xuất {theory_count} câu lý thuyết, còn lại "
            f"{image_count} câu hình ảnh) [Y/n]: "
        )
    if 0 < done < theory_count:
        remaining = theory_count - done
        return (
            f"Đã trích xuất dữ liệu từ Gemini Notebook cho {done}/{theory_count} "
            f"câu lý thuyết (còn lại {image_count} câu hình ảnh), "
            f"tiếp tục trích xuất {remaining} câu còn lại? [Y/n]: "
        )
    return (
        f"Đã nạp đủ dữ liệu Gemini Notebook ({theory_count}/{theory_count} "
        "câu lý thuyết) từ bản lưu tự động."
    )


def _options(options: list[str]) -> list[dict[str, str]]:
    result = []
    for option in options:
        match = re.match(r"^\s*([A-D])\s*[.)]\s*(.*)$", option, re.I)
        if match:
            result.append({"key": match.group(1).upper(), "text": match.group(2).strip()})
        else:
            result.append({"key": chr(ord("A") + len(result)), "text": option.strip()})
    return result


def _copy_asset(image_path: str | None, assets_dir: Path) -> str | None:
    if not image_path:
        return None
    source = Path(image_path)
    if not source.exists():
        raise FileNotFoundError(f"Không tìm thấy ảnh câu hỏi: {source}")
    assets_dir.mkdir(parents=True, exist_ok=True)
    target = assets_dir / source.name
    if source.resolve() != target.resolve():
        shutil.copy2(source, target)
    return f"assets/{target.name}"


def _cohort(pdf_path: Path) -> str:
    match = re.search(r"(?<![A-Za-z0-9])(Y\d{2,4})(?!\d)", pdf_path.stem, re.I)
    return match.group(1).upper() if match else ""


def _extract_clean_json_object(raw: str) -> dict[str, Any]:
    try:
        parsed = extract_clean_json(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _resolve_subject(pdf_path: Path, explicit_subject: str) -> tuple[str, bool]:
    if explicit_subject:
        slug = slugify_vi(explicit_subject)
        return slug or "tong-hop", True
    if pdf_path.parent != DEFAULT_INPUT and pdf_path.parent.parent == DEFAULT_INPUT:
        slug = slugify_vi(pdf_path.parent.name)
        if slug:
            return slug, True
    return "", False


async def _step2_classify(
    exam_id: str,
    questions: list[QuestionItem],
    notebook_id: str,
    force: bool,
    file_key: str | None = None,
    source_hash: str | None = None,
) -> dict[str, int]:
    cache_path = _resolve_cache_path(file_key, "step2_grouped", source_hash)
    short_all = [q for q in questions if q.bucket == "short"]
    group_by_id: dict[str, int] = {}
    if not force and cache_path.is_file():
        data = _load_json(cache_path, source_hash)
        if isinstance(data, dict) and isinstance(data.get("group_by_id"), dict):
            hashes = (
                data["hash_by_id"]
                if isinstance(data.get("hash_by_id"), dict)
                else {}
            )
            by_id = {q.id: q for q in questions}
            for k, v in data["group_by_id"].items():
                q = by_id.get(str(k))
                if q is not None and _cache_entry_valid(q, hashes):
                    group_by_id[str(k)] = int(v)
            if all(q.id in group_by_id for q in short_all):
                print(
                    f"[Phân nhóm lại bằng Notebook] Dùng cache "
                    f"({len(group_by_id)}/{len(short_all)} câu Short).",
                    flush=True,
                )
                return group_by_id

    short = [q for q in short_all if q.id not in group_by_id]
    if short:
        _print_status(
            f"[Phân nhóm lại bằng Notebook] Cần phân loại {len(short)} câu Short "
            f"(tối đa {STEP2_CLASSIFY_BATCH_SIZE} câu mỗi request).",
            f"Phân nhóm Notebook: {len(short)} câu Short",
        )
    async with common.notebooklm_client(chat_timeout=300) as client:
        for start in range(0, len(short), STEP2_CLASSIFY_BATCH_SIZE):
            chunk = short[start:start + STEP2_CLASSIFY_BATCH_SIZE]
            print(
                f"  → [Phân nhóm lại bằng Notebook] Request "
                f"{start // STEP2_CLASSIFY_BATCH_SIZE + 1}/"
                f"{(len(short) + STEP2_CLASSIFY_BATCH_SIZE - 1) // STEP2_CLASSIFY_BATCH_SIZE}: "
                f"{len(chunk)} câu.",
                flush=True,
            )
            payload = [
                {"id": q.id, "stem": q.stem, "options": q.options}
                for q in chunk
            ]
            prompt = render_prompt(
                "exam_solver_step2_classify",
                data=json.dumps(payload, ensure_ascii=False),
            )
            try:
                result = await _ask_notebook_with_rate_limit_wait(
                    client,
                    notebook_id,
                    prompt,
                    label=(
                        f"file {exam_id}, nhóm câu "
                        f"{', '.join(q.id for q in chunk)} "
                        f"({start // STEP2_CLASSIFY_BATCH_SIZE + 1}/"
                        f"{(len(short) + STEP2_CLASSIFY_BATCH_SIZE - 1) // STEP2_CLASSIFY_BATCH_SIZE})"
                    ),
                    max_retry=3,
                    timeout=300,
                )
            except NotebookStop:
                classified = {
                    q.id: group_by_id[q.id]
                    for q in short_all
                    if q.id in group_by_id
                }
                _atomic_json_write(
                    cache_path,
                    {
                        "exam_id": exam_id,
                        "source_hash": source_hash,
                        "group_by_id": classified,
                        "hash_by_id": {
                            q.id: _q_hash(q)
                            for q in short_all
                            if q.id in classified
                        },
                    },
                    merge_existing=False,
                )
                raise
            parsed = _extract_clean_json_object(result)
            for item in parsed.get("groups", []) if isinstance(parsed, dict) else []:
                if not isinstance(item, dict):
                    continue
                try:
                    group = int(item["group_id"])
                except (KeyError, TypeError, ValueError):
                    continue
                if 1 <= group <= 6:
                    group_by_id[str(item["id"])] = group
    for q in short:
        if q.id not in group_by_id:
            group_by_id[q.id] = q.hint_group if q.hint_group in range(1, 7) else 4
    _atomic_json_write(
        cache_path,
        {
            "exam_id": exam_id,
            "source_hash": source_hash,
            "group_by_id": group_by_id,
            "hash_by_id": {q.id: _q_hash(q) for q in short_all},
        },
    )
    return group_by_id


def _print_distribution(questions: list[QuestionItem], grouped: dict[str, int]) -> None:
    counts = {n: 0 for n in range(1, 9)}
    for q in questions:
        if q.bucket == "short":
            counts[grouped.get(q.id, q.hint_group or 4)] += 1
        elif q.bucket == "long_clinical":
            counts[7] += 1
        elif q.bucket == "image":
            counts[8] += 1
    print("Phân bố câu hỏi:")
    for group_id in range(1, 9):
        print(f"  {group_id}: {GROUP_NAMES[group_id]} = {counts[group_id]}")


async def _step3_rag(
    exam_id: str,
    questions: list[QuestionItem],
    grouped: dict[str, int],
    notebook_id: str,
    force: bool,
    checkpoint_dir: Path | None = None,
    file_key: str | None = None,
    source_hash: str | None = None,
) -> dict[str, str]:
    notebook_cache_path = _resolve_cache_path(file_key, "step3_rag", source_hash)
    checkpoint_cache_path = (
        checkpoint_dir / "notebook_rag.json" if checkpoint_dir is not None else None
    )
    theory_ids, rag_by_id, done = _rag_cache_state(
        exam_id, questions, checkpoint_dir, force, file_key, source_hash
    )
    saved_cache = _load_json(notebook_cache_path, source_hash)
    if (
        not saved_cache.get("rag_by_id")
        and checkpoint_cache_path is not None
        and checkpoint_cache_path.is_file()
    ):
        saved_cache = _load_json(checkpoint_cache_path, source_hash)
    saved_rag = (
        dict(saved_cache["rag_by_id"])
        if isinstance(saved_cache.get("rag_by_id"), dict)
        else {}
    )
    saved_hashes = (
        dict(saved_cache["hash_by_id"])
        if isinstance(saved_cache.get("hash_by_id"), dict)
        else {}
    )
    cache_sources_backed_up = False
    theory_count = len(theory_ids)
    hash_by_q = {q.id: _q_hash(q) for q in questions}
    if done == theory_count:
        print(
            f"[Trích xuất từ Notebook] Dùng cache RAG "
            f"({done}/{theory_count} câu lý thuyết).",
            flush=True,
        )
        return rag_by_id

    theory_questions = [
        q for q in questions
        if q.bucket in {"short", "long_clinical"} and q.id not in rag_by_id
    ]
    _print_status(
        f"[Trích xuất từ Notebook] Cần truy xuất {len(theory_questions)} câu "
        f"lý thuyết (mỗi request một câu; đã có {done}/{theory_count}).",
        f"Trích xuất Notebook: {len(theory_questions)} câu",
    )
    async with common.notebooklm_client(chat_timeout=300) as client:
        for q in theory_questions:
            payload = [{"id": q.id, "stem": q.stem, "options": q.options}]
            prompt = render_prompt(
                "exam_solver_step3_rag",
                data=json.dumps(payload, ensure_ascii=False),
            )
            done = sum(1 for q_id in theory_ids if q_id in rag_by_id)
            answer = await _ask_notebook_with_rate_limit_wait(
                client,
                notebook_id,
                prompt,
                label=f"file {exam_id}, câu {q.id} ({done + 1}/{theory_count})",
                max_retry=3,
                timeout=300,
            )
            parsed = _extract_clean_json_object(answer)
            facts = ""
            for item in parsed.get("rag", []) if isinstance(parsed, dict) else []:
                if isinstance(item, dict) and str(item.get("id")) == q.id:
                    facts = str(item.get("facts") or "").strip()
                    break
            rag_by_id[q.id] = facts
            if not cache_sources_backed_up:
                _backup_notebook_cache(notebook_cache_path)
                if checkpoint_cache_path is not None:
                    _backup_notebook_cache(checkpoint_cache_path)
                cache_sources_backed_up = True
            saved_rag.update(rag_by_id)
            saved_hashes.update({
                k: hash_by_q[k] for k in rag_by_id if k in hash_by_q
            })
            _atomic_json_write(
                notebook_cache_path,
                {
                    "exam_id": exam_id,
                    "source_hash": source_hash,
                    "rag_by_id": saved_rag,
                    "hash_by_id": saved_hashes,
                    "empty_rag_cleaned": True,
                },
            )
            _backup_notebook_cache(notebook_cache_path)
            done = sum(1 for q_id in theory_ids if q_id in rag_by_id)
            _print_status(
                f"  ✓ [Trích xuất từ Notebook {done}/{theory_count}] "
                f"{q.id} đã lưu.",
                f"✓ Trích xuất {done}/{theory_count} ({q.id})",
            )
    return rag_by_id


def _validate_results(raw: Any, expected: set[str], require_formula: bool) -> list[dict[str, Any]]:
    if not isinstance(raw, dict) or not isinstance(raw.get("results"), list):
        raise ValueError("LLM không trả về object JSON có trường results")
    results = []
    seen = set()
    for item in raw["results"]:
        if not isinstance(item, dict):
            raise ValueError("Một kết quả LLM không phải object")
        item_id = str(item.get("id", ""))
        try:
            group_id = int(item["group_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Kết quả {item_id or '<không id>'} thiếu group_id") from exc
        if item_id not in expected or item_id in seen or group_id not in range(1, 9):
            raise ValueError(f"Kết quả không hợp lệ: id={item_id!r}, group_id={group_id}")
        answer = str(item.get("answer", "")).strip().upper()
        if answer not in {"A", "B", "C", "D"}:
            raise ValueError(f"Đáp án không hợp lệ cho {item_id}: {answer!r}")
        results.append({
            "id": item_id,
            "group_id": group_id,
            "hint": str(item.get("hint", "")).strip(),
            "formula_work": _strict_null(item.get("formula_work")) if require_formula else None,
            "answer": answer,
            "explanation": str(item.get("explanation", "")).strip(),
        })
        seen.add(item_id)
    if seen != expected:
        raise ValueError(f"LLM bỏ sót câu: {sorted(expected - seen)}")
    return results


STUDENT_NOTE_GUIDE = (
    "student_note là ghi chú của sinh viên (chữ đỏ/viết tay) KHÔNG thuộc đề gốc. "
    "Chỉ dùng như gợi ý (hint) tham khảo, có thể sai. Nếu mâu thuẫn với "
    "rag_context hoặc kiến thức chuẩn thì ưu tiên rag_context/kiến thức chuẩn "
    "và nêu rõ trong explanation."
)


def _solve_batch(
    router: LLMRouter,
    batch: dict[str, Any],
    backend: str = "auto",
) -> list[dict[str, Any]]:
    require_formula = bool(batch["require_formula_work"])
    formula_schema = '"str"' if require_formula else "null"
    system = render_prompt("exam_solver_pass1", formula_schema=formula_schema)
    payload = []
    has_note = False
    for q in batch["questions"]:
        payload.append({
            "id": q["id"],
            "group_id": q["group_id"],
            "stem": q["stem"],
            "options": q["options"],
            "rag_context": q.get("rag_context", ""),
        })
        if q.get("student_note"):
            payload[-1]["student_note"] = q["student_note"]
            has_note = True
        if q["group_id"] == 8:
            payload[-1]["image_path"] = q["image_path"]
    body: dict[str, Any] = {"questions": payload}
    if has_note:
        body["student_note_guide"] = STUDENT_NOTE_GUIDE
    raw = router.generate_json(
        system,
        json.dumps(body, ensure_ascii=False),
        image_path=batch.get("image_path"),
        backend=backend,
    )
    return _validate_results(raw, {q["id"] for q in batch["questions"]}, require_formula)


def _audit(result: dict[str, Any], raw_key: str) -> dict[str, Any]:
    raw_key = raw_key.strip().upper()
    result.setdefault("group_id", 8)
    result.setdefault("hint", None)
    result.setdefault("formula_work", None)
    result["status"] = (
        "ai_only" if not raw_key
        else "verified" if result["answer"] == raw_key
        else "conflict"
    )
    return result


def _normalize_exam_question_fields(question: dict[str, Any]) -> dict[str, Any]:
    question = normalize_nfc(question)
    question["textbook_excerpt"] = clean_exam_text(
        _strict_null(question.get("textbook_excerpt")) or ""
    ) or None
    question["stem"] = clean_exam_text(question.get("stem"))
    question["explanation"] = clean_exam_text(question.get("explanation"))
    options = question.get("options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict):
                option["text"] = clean_exam_text(option.get("text"))
    question["student_note"] = clean_exam_text(question.get("student_note"))
    question["note_ref"] = None
    return question


def _group_counts_and_conflicts(questions: list[dict[str, Any]]) -> tuple[dict[str, int], int]:
    group_counts = {str(group_id): 0 for group_id in range(1, 9)}
    conflict_count = 0
    for question in questions:
        try:
            group_id = int(question.get("group_id"))
        except (TypeError, ValueError):
            continue
        if str(group_id) in group_counts:
            group_counts[str(group_id)] += 1
        if _normalized_status(question.get("status")) == "conflict":
            conflict_count += 1
    return group_counts, conflict_count


def _generate_exams_manifest(out_root: Path) -> Path:
    subjects = []
    for subject_dir in sorted((path for path in out_root.iterdir() if path.is_dir()), key=lambda path: path.name):
        bank_path = subject_dir / "bank.json"
        if not bank_path.is_file():
            continue
        try:
            bank = json.loads(bank_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(bank, dict):
            continue

        subject = str(bank.get("subject") or subject_dir.name)
        subject_label = str(
            bank.get("subject_label")
            or subject
        )
        bank_questions = bank.get("questions", [])
        if not isinstance(bank_questions, list):
            bank_questions = []

        exams = []
        bank_exams = bank.get("exams", [])
        if not isinstance(bank_exams, list):
            bank_exams = []
        for exam in bank_exams:
            if not isinstance(exam, dict):
                continue
            exam_id = str(exam.get("exam_id") or "")
            exam_questions = [
                question
                for question in bank_questions
                if isinstance(question, dict) and str(question.get("exam_id") or "") == exam_id
            ]
            group_counts, conflict_count = _group_counts_and_conflicts(exam_questions)
            question_count = len(exam_questions)
            if "question_count" in exam:
                try:
                    question_count = int(exam.get("question_count") or question_count)
                except (TypeError, ValueError):
                    question_count = len(exam_questions)
            try:
                default_time_sec = int(exam.get("default_time_sec") or 3600)
            except (TypeError, ValueError):
                default_time_sec = 3600
            exams.append({
                "exam_id": exam_id,
                "cohort": str(exam.get("cohort") or ""),
                "title": str(exam.get("title") or exam_id),
                "default_time_sec": default_time_sec,
                "question_count": question_count,
                "group_counts": group_counts,
                "conflict_count": conflict_count,
            })

        subjects.append({
            "subject": unicodedata.normalize("NFC", subject),
            "subject_label": subject_label,
            "exams": exams,
        })

    manifest_path = out_root / "exams-manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps({"subjects": subjects}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def _export_exam(
    pdf_path: Path,
    out_root: Path,
    subject: str,
    subject_label: str,
    questions: list[QuestionItem],
    results: dict[str, dict[str, Any]],
    rag_by_id: dict[str, str],
) -> Path:
    subject_dir = out_root / subject
    assets_dir = subject_dir / "assets"
    subject_dir.mkdir(parents=True, exist_ok=True)
    exam_id = pdf_path.stem
    exported = []
    used_ids: set[str] = set()
    for q in questions:
        item_id = f"{exam_id}_Q{q.q_num}"
        unique_id = item_id
        suffix = 1
        while unique_id in used_ids:
            unique_id = f"{item_id}_{suffix}"
            suffix += 1
        used_ids.add(unique_id)
        result = results[q.id]
        exported.append({
            "id": unique_id,
            "exam_id": exam_id,
            "cohort": _cohort(pdf_path),
            "num": int(q.q_num) if str(q.q_num).isdigit() else q.q_num,
            "group_id": result["group_id"],
            "group_name": GROUP_NAMES[result["group_id"]],
            "stem": q.stem,
            "options": _options(q.options),
            "answer": result["answer"],
            "status": result["status"],
            "legacy_key": _strict_null(q.raw_key),
            "student_note": _strict_null(q.student_note),
            "hint": result["hint"],
            "formula_work": _strict_null(result["formula_work"]),
            "explanation": result["explanation"],
            "textbook_excerpt": _strict_null(rag_by_id.get(q.id)),
            "note_ref": None,
            "image": _copy_asset(q.image_path, assets_dir),
        })
    payload = {
        "exam_id": unicodedata.normalize("NFC", exam_id),
        "cohort": _cohort(pdf_path),
        "subject": subject,
        "subject_label": unicodedata.normalize("NFC", subject_label),
        "title": unicodedata.normalize("NFC", exam_id),
        "default_time_sec": 3600,
        "question_count": len(exported),
        "questions": exported,
    }
    exam_path = subject_dir / f"{exam_id}.json"
    payload = clean_exam_strings(payload)
    for question in payload["questions"]:
        _normalize_exam_question_fields(question)
    issues = validate_exam_data(payload)
    if issues:
        print("  ⚠ [Gate] JSON đề có cảnh báo bất thường:", flush=True)
        if isinstance(issues, list):
            for issue in issues:
                print(f"  - {issue}", flush=True)
        else:
            print(f"  - {issues}", flush=True)
        print(f"  ⚠ Vẫn ghi file, hãy kiểm tra lại thủ công: {exam_path}", flush=True)
    exam_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"  ✓ Đã xuất file: {exam_path}", flush=True)
    return exam_path


def _merge_bank(subject_dir: Path, subject: str, subject_label: str) -> None:
    exams = []
    questions = []
    seen_exam_ids = set()
    for path in sorted(subject_dir.glob("*.json")):
        if path.name == "bank.json":
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(payload, dict):
            continue
        exam_id = str(payload.get("exam_id") or "").strip()
        if not exam_id:
            continue
        exam_questions = payload.get("questions", []) or []
        if not isinstance(exam_questions, list):
            exam_questions = []
        for question in exam_questions:
            if isinstance(question, dict):
                _normalize_exam_question_fields(question)
        payload["questions"] = exam_questions
        exam_id = str(payload["exam_id"])
        if exam_id in seen_exam_ids:
            continue
        seen_exam_ids.add(exam_id)
        exams.append({
            "exam_id": exam_id,
            "cohort": payload.get("cohort", ""),
            "title": payload.get("title", exam_id),
            "default_time_sec": payload.get("default_time_sec", 3600),
            "question_count": len(exam_questions),
        })
        questions.extend(_normalize_exam_question_fields(question)
                        for question in exam_questions
                        if isinstance(question, dict))
    bank = {
        "subject": unicodedata.normalize("NFC", subject),
        "subject_label": unicodedata.normalize("NFC", subject_label),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "total_questions": len(questions),
        "exams": exams,
        "questions": questions,
    }
    bank_path = subject_dir / "bank.json"
    bank = clean_exam_strings(bank)
    bank_issues = validate_exam_data(bank)
    if bank_issues:
        print("  ⚠ [Gate] bank.json có cảnh báo bất thường:", flush=True)
        if isinstance(bank_issues, list):
            for issue in bank_issues:
                print(f"  - {issue}", flush=True)
        else:
            print(f"  - {bank_issues}", flush=True)
        print(f"  ⚠ Vẫn ghi bank.json, hãy kiểm tra lại thủ công: {bank_path}", flush=True)
    bank_path.write_text(
        json.dumps(bank, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"  ✓ Đã xuất file: {bank_path}", flush=True)
    _generate_exams_manifest(subject_dir.parent)


@dataclass
class ExamJob:
    pdf_path: Path
    out_root: Path
    subject: str
    subject_label: str
    formula_mode: str
    questions: list[QuestionItem]
    file_key: str = ""
    source_hash: str = ""
    logger: ExamFileLogger | None = None


@dataclass
class NotebookResult:
    buckets: list[dict[str, Any]]
    grouped: dict[str, int]
    rag: dict[str, str]


def _rag_cache_state(
    exam_id: str,
    questions: list[QuestionItem],
    checkpoint_dir: Path | None,
    force: bool,
    file_key: str | None = None,
    source_hash: str | None = None,
) -> tuple[set[str], dict[str, Any], int]:
    if not force:
        _cleanup_empty_rag_once(file_key, source_hash, checkpoint_dir)
    theory_ids = {
        q.id for q in questions
        if q.bucket in {"short", "long_clinical"}
    }
    notebook_cache = _load_json(
        _resolve_cache_path(file_key, "step3_rag", source_hash),
        source_hash,
    )
    if (
        not notebook_cache.get("rag_by_id")
        and checkpoint_dir is not None
        and (checkpoint_dir / "notebook_rag.json").is_file()
    ):
        notebook_cache = _load_json(
            checkpoint_dir / "notebook_rag.json", source_hash
        )
    if force:
        notebook_cache = {}
    raw_rag = (
        notebook_cache.get("rag_by_id", {})
        if isinstance(notebook_cache.get("rag_by_id"), dict)
        else {}
    )
    hashes = (
        notebook_cache["hash_by_id"]
        if isinstance(notebook_cache.get("hash_by_id"), dict)
        else {}
    )
    by_id = {q.id: q for q in questions}
    cached_rag = {
        str(k): str(v)
        for k, v in raw_rag.items()
        if str(k) in by_id and _cache_entry_valid(by_id[str(k)], hashes)
    }
    done = sum(1 for q_id in theory_ids if q_id in cached_rag)
    return theory_ids, cached_rag, done


def _notebook_gate(job: ExamJob, force: bool, yes: bool) -> bool:
    """Hỏi xác nhận NotebookLM TRƯỚC khi chạy song song. False = bỏ qua file này."""
    exam_id = unicodedata.normalize("NFC", job.pdf_path.stem)
    route_and_batch(job.questions, job.formula_mode)  # gán q.bucket
    checkpoint_dir = _exam_checkpoint_dir(job.file_key, job.source_hash)
    theory_ids, _, done = _rag_cache_state(
        exam_id, job.questions, checkpoint_dir, force,
        job.file_key, job.source_hash,
    )
    theory_count = len(theory_ids)
    image_count = sum(1 for q in job.questions if q.bucket == "image")
    message = _gemini_notebook_confirmation(done, theory_count, image_count)
    if done == theory_count:
        print(message)
        return True
    if yes:
        return True
    try:
        answer = prompt_input(f"[{job.pdf_path.name}] {message}").strip().lower()
    except EOFError:
        print()
        raise SystemExit(
            "Không có dữ liệu tương tác. Dùng --yes để bỏ gate xác nhận "
            "Gemini Notebook."
        )
    if answer in {"n", "no", "không", "khong"}:
        print(f"Bỏ qua {job.pdf_path.name} (không trích xuất NotebookLM).")
        return False
    return True


async def _stage_notebook(
    job: ExamJob, force: bool, notebook_id: str
) -> NotebookResult:
    """Luồng 1: NotebookLM (Step 2 phân loại + Step 3 RAG)."""
    exam_id = unicodedata.normalize("NFC", job.pdf_path.stem)
    questions = job.questions
    buckets = route_and_batch(questions, job.formula_mode)
    grouped = await _step2_classify(
        exam_id, questions, notebook_id, force, job.file_key, job.source_hash
    )
    for q in questions:
        if q.bucket == "short":
            q.hint_group = grouped.get(q.id, q.hint_group or 4)
    _print_distribution(questions, grouped)
    checkpoint_dir = _exam_checkpoint_dir(job.file_key, job.source_hash)
    rag = await _step3_rag(
        exam_id, questions, grouped, notebook_id, force, checkpoint_dir,
        job.file_key, job.source_hash,
    )
    return NotebookResult(buckets=buckets, grouped=grouped, rag=rag)


async def _stage_solve(
    job: ExamJob,
    nb: NotebookResult,
    web_model: str,
    web_gem: str,
    force: bool,
    backend: str,
) -> None:
    """Luồng 2: giải đề bằng DeepSeek (nếu bật) / Gemini API / Gemini Web."""
    pdf_path, out_root = job.pdf_path, job.out_root
    questions, buckets, grouped, rag = (
        job.questions, nb.buckets, nb.grouped, nb.rag
    )
    exam_id = unicodedata.normalize("NFC", pdf_path.stem)
    checkpoint_dir = _exam_checkpoint_dir(job.file_key, job.source_hash)
    ds_enabled = _deepseek_enabled()
    router = _make_router(web_model, web_gem, ds_enabled)
    cache_path = _resolve_cache_path(job.file_key, "step4_batches", job.source_hash)
    cache = {} if force else _load_json(cache_path, job.source_hash)
    batch_results = cache.get("batches", {}) if isinstance(cache.get("batches"), dict) else {}

    subbatches: list[dict[str, Any]] = []
    for bucket in buckets:
        items = bucket["questions"]
        require_formula = bool(bucket["require_formula_work"])
        if bucket["bucket"] == "image":
            by_image: dict[str, list[dict[str, Any]]] = {}
            for item in items:
                image_path = item.get("image_path")
                if image_path:
                    by_image.setdefault(str(image_path), []).append(item)
            subchunks = []
            for image_items in by_image.values():
                subchunks.extend(
                    image_items[i:i + 2] for i in range(0, len(image_items), 2)
                )
        elif bucket["bucket"] == "short":
            subchunks = [items[i:i + 8] for i in range(0, len(items), 8)]
        else:
            subchunks = [items[i:i + 4] for i in range(0, len(items), 4)]

        for chunk in subchunks:
            enriched = []
            for item in chunk:
                q = next((x for x in questions if x.id == item["id"]), None)
                if q is None:
                    continue
                if q.bucket == "image":
                    group_id = 8
                elif q.bucket == "long_clinical":
                    group_id = 7
                else:
                    group_id = grouped.get(q.id, q.hint_group or 4)
                entry = {
                    "id": q.id,
                    "group_id": group_id,
                    "stem": q.stem,
                    "options": q.options,
                    "hint_group": q.hint_group,
                    "image_path": q.image_path,
                    "rag_context": "" if q.bucket == "image" else rag.get(q.id, ""),
                }
                if q.student_note:  # chỉ thêm khi có, để giữ nguyên hash cache cũ
                    entry["student_note"] = q.student_note
                enriched.append(entry)
            if not enriched:
                continue
            if bucket["bucket"] == "image":
                subbatch = {
                    "require_formula_work": False,
                    "questions": enriched,
                    "image_path": enriched[0]["image_path"],
                }
            else:
                subbatch = {
                    "require_formula_work": require_formula,
                    "questions": enriched,
                }
            subbatches.append(subbatch)

    restored_keys = [
        key for key in (_json_hash(batch) for batch in subbatches)
        if key in batch_results and _valid_batch_cache(batch_results[key], subbatches[
            next(i for i, candidate in enumerate(subbatches) if _json_hash(candidate) == key)
        ])
    ]
    engines: list[str] = []
    if ds_enabled and parse_list(
        os.getenv("DEEPSEEK_API_KEYS", "") + "," + os.getenv("DEEPSEEK_API_KEY", "")
    ):
        engines.append("DeepSeek API")
    gemini_keys = parse_list(os.getenv("GEMINI_API_KEYS", "") + "," + os.getenv("GEMINI_API_KEY", ""))
    if gemini_keys:
        exam_model = priority_exam_models(
            os.getenv("EXAM_SOLVER_GEMINI_MODEL", os.getenv("GEMINI_MODEL", "")),
            allow_lite=True,
        )[0]
        engines.append(f"Gemini API ({len(gemini_keys)} keys, ưu tiên {exam_model})")
    engines.append("Gemini Web")
    if backend == "web":
        engines = ["Gemini Web"]
    tag = f"[Giải đề · {pdf_path.name}]"
    print(f"{tag} Engines sẵn sàng: {', '.join(engines)}", flush=True)
    print(
        f"{tag} Tổng {len(subbatches)} batch "
        f"({len(questions)} câu) | Đã khôi phục từ cache: {len(restored_keys)} batch "
        f"| Cần gọi API: {len(subbatches) - len(restored_keys)} batch.",
        flush=True,
    )

    total_batches = len(subbatches)
    for batch_idx, subbatch in enumerate(subbatches, start=1):
        key = _json_hash(subbatch)
        if key in batch_results and _valid_batch_cache(batch_results[key], subbatch):
            continue
        batch_questions = subbatch["questions"]
        first_id = batch_questions[0]["id"]
        last_id = batch_questions[-1]["id"]
        batch_engine, batch_model = router.describe_next(
            subbatch.get("image_path"),
            backend,
        )
        if not ds_enabled and "deepseek" in f"{batch_engine} {batch_model}".lower():
            raise RuntimeError(
                "DEEPSEEK_giai_de đang tắt nhưng router vẫn chọn DeepSeek. "
                "Hãy cho LLMRouter hỗ trợ tham số allow_deepseek (xem hướng dẫn)."
            )
        print(
            f"  → {tag} [Batch {batch_idx}/{total_batches}] Đang giải "
            f"{len(batch_questions)} câu (Câu {first_id}–{last_id}) "
            f"bằng {batch_engine} ({batch_model})...",
            flush=True,
        )
        started = time.monotonic()
        try:
            # _solve_batch là hàm đồng bộ/blocking → đẩy sang thread để luồng
            # NotebookLM của file kế tiếp không bị chặn.
            results = await asyncio.to_thread(
                _solve_batch, router, subbatch, backend
            )
            batch_results[key] = {"results": results}
            _atomic_json_write(
                cache_path, {"source_hash": job.source_hash, "batches": batch_results}
            )
            print(
                f"  ✓ {tag} [Batch {batch_idx}/{total_batches}] Hoàn thành trong "
                f"{time.monotonic() - started:.1f}s (đã lưu tự động).",
                flush=True,
            )
        except (KeyboardInterrupt, asyncio.CancelledError):
            raise
        except Exception as exc:
            kind = "hình ảnh" if subbatch.get("image_path") else "lý thuyết"
            print(
                f"  ⚠ {tag} [Batch {batch_idx}/{total_batches}] Lỗi batch {kind}, "
                f"đã ghi nhận và tiếp tục: {exc}",
                flush=True,
            )
            error_results = [
                {
                    "id": q["id"],
                    "answer": None,
                    "explanation": f"Lỗi batch {kind}: {exc}",
                    "status": "ai_only",
                }
                for q in batch_questions
            ]
            batch_results[key] = {"results": error_results, "error": str(exc)}
            _atomic_json_write(
                cache_path, {"source_hash": job.source_hash, "batches": batch_results}
            )

    all_results = {
        item["id"]: item
        for cached in batch_results.values()
        for item in cached.get("results", [])
        if isinstance(item, dict) and item.get("id")
    }
    for q in questions:
        if q.id not in all_results:
            all_results[q.id] = {
                "id": q.id,
                "answer": None,
                "explanation": "Batch chưa giải được; chưa có kết quả",
                "status": "ai_only",
            }
        all_results[q.id] = _audit(all_results[q.id], q.raw_key or "")
    _export_exam(
        pdf_path, out_root, job.subject, job.subject_label,
        questions, all_results, rag,
    )
    _merge_bank(out_root / job.subject, job.subject, job.subject_label)


async def run_pipeline(
    jobs: list[ExamJob],
    *,
    force: bool,
    web_model: str,
    web_gem: str,
    backend: str,
) -> tuple[list[str], str]:
    """Chạy gối đầu 2 luồng.

    Luồng 1 (producer): NotebookLM lần lượt từng file.
    Luồng 2 (consumer): giải đề từng file ngay khi NotebookLM của file đó xong.
    Trả về (danh sách lỗi theo file, thông báo dừng sớm nếu có).
    """
    _configure_deepseek()
    notebook_id = common.read_notebook_id()
    owned_loggers: list[ExamFileLogger] = []
    for job in jobs:
        if not job.file_key or not job.source_hash:
            job.file_key, job.source_hash, _ = _prepare_file_cache(job.pdf_path)
        if job.logger is None:
            job.logger = ExamFileLogger(job.pdf_path)
            owned_loggers.append(job.logger)
    queue: asyncio.Queue[tuple[ExamJob, NotebookResult] | None] = asyncio.Queue()
    failures: list[str] = []
    stop: dict[str, str] = {"msg": ""}
    started_loggers: set[int] = set()

    async def producer() -> None:
        try:
            for job in jobs:
                logger = job.logger
                if logger is None:
                    raise RuntimeError(f"Chưa khởi tạo logger cho {job.pdf_path}.")
                started_loggers.add(id(logger))
                token = activate_logger(logger)
                name = job.pdf_path.name
                try:
                    print(f"[NotebookLM - Trích xuất] ▶ {name}", flush=True)
                    nb = await _stage_notebook(job, force, notebook_id)
                except NotebookStop as exc:
                    stop["msg"] = str(exc)
                    logger.write(f"⚠ {exc}\n")
                    logger.finish(False)
                    break
                except Exception as exc:  # noqa: BLE001
                    failures.append(f"{name} (NotebookLM): {exc}")
                    print(f"[NotebookLM - Trích xuất] ✗ {name}: {exc}", flush=True)
                    logger.exception(exc)
                    logger.finish(False)
                    continue
                finally:
                    restore_logger(token)
                token = activate_logger(logger)
                print(f"[NotebookLM - Trích xuất] ✓ {name} → chuyển sang luồng giải đề", flush=True)
                try:
                    await queue.put((job, nb))
                finally:
                    restore_logger(token)
        finally:
            await queue.put(None)

    async def consumer() -> None:
        while True:
            item = await queue.get()
            if item is None:
                break
            job, nb = item
            logger = job.logger
            if logger is None:
                raise RuntimeError(f"Chưa khởi tạo logger cho {job.pdf_path}.")
            token = activate_logger(logger)
            succeeded = True
            try:
                await _stage_solve(job, nb, web_model, web_gem, force, backend)
            except Exception as exc:  # noqa: BLE001
                succeeded = False
                failures.append(f"{job.pdf_path.name} (giải đề): {exc}")
                print(f"[Giải đề] ✗ {job.pdf_path.name}: {exc}", flush=True)
                logger.exception(exc)
            finally:
                logger.finish(succeeded)
                restore_logger(token)

    await asyncio.gather(producer(), consumer())
    for logger in owned_loggers:
        if not logger._finished:
            logger.finish(id(logger) in started_loggers)
    return failures, stop["msg"]


async def solve_exam_async(
    pdf_path: Path,
    out_root: Path,
    subject: str,
    subject_label: str,
    formula_mode: str,
    web_model: str,
    web_gem: str,
    force: bool,
    yes: bool,
    backend: str = "auto",
    ai_review: bool | None = None,
) -> None:
    """Giải 1 file (giữ API cũ): NotebookLM rồi giải đề, tuần tự."""
    logger = ExamFileLogger(pdf_path)
    token = activate_logger(logger)
    try:
        file_key, source_hash, _ = _prepare_file_cache(pdf_path)
        questions = preprocess_pdf(
            pdf_path,
            DEFAULT_IMG_DIR / file_key / source_hash,
            ai_review=ai_review,
            review_force=force,
        )
        if not questions:
            raise ValueError(f"Không nhận diện được câu hỏi trong {pdf_path}")
        job = ExamJob(
            pdf_path, out_root, subject, subject_label, formula_mode, questions,
            file_key, source_hash, logger,
        )
        if not await asyncio.to_thread(_notebook_gate, job, force, yes):
            raise SystemExit("Đã dừng trước Step 3.")
        failures, stop = await run_pipeline(
            [job], force=force, web_model=web_model, web_gem=web_gem, backend=backend
        )
        if stop:
            raise SystemExit(stop)
        if failures:
            raise RuntimeError(failures[0])
        logger.finish(True)
    except Exception as exc:
        logger.exception(exc)
        logger.finish(False)
        raise
    finally:
        if not logger._finished:
            logger.finish(False)
        restore_logger(token)


async def _process_exam_file(
    pdf_path: Path,
    out_dir: Path,
    args: argparse.Namespace,
    formula_mode: str,
) -> tuple[bool, list[str], str]:
    logger = ExamFileLogger(pdf_path)
    token = activate_logger(logger)
    failures: list[str] = []
    try:
        subject, resolved = _resolve_subject(pdf_path, args.subject)
        subject_label = ""
        if not resolved:
            detected = detect_subject_slug(pdf_path)
            if args.yes:
                subject = detected
                subject_label = detect_subject_label(pdf_path, detected)
            else:
                try:
                    answer = prompt_input(
                        f"Nhập tên môn học / subject slug (Enter = {detected}): "
                    ).strip()
                except EOFError:
                    print()
                    print(
                        f"Không có dữ liệu tương tác; dùng subject mặc định: {detected}"
                    )
                    answer = ""
                answer = _fix_surrogates(answer)
                subject_label = unicodedata.normalize(
                    "NFC",
                    answer or detect_subject_label(pdf_path, detected),
                )
                subject = slugify_vi(answer or subject_label) or detected
        elif args.subject and slugify_vi(args.subject) != args.subject.lower():
            subject_label = unicodedata.normalize("NFC", args.subject)
        else:
            subject_label = detect_subject_label(pdf_path, subject)
        subject = subject or "tong-hop"
        subject_label = unicodedata.normalize(
            "NFC",
            subject_label or detect_subject_label(pdf_path, subject),
        )

        file_key, source_hash, _ = _prepare_file_cache(pdf_path)
        questions = preprocess_pdf(
            pdf_path,
            DEFAULT_IMG_DIR / file_key / source_hash,
            ai_review=False if args.no_ai_review else None,
            review_force=args.force,
        )
        if not questions:
            print(f"⚠ Không nhận diện được câu hỏi trong {pdf_path}, bỏ qua.")
            logger.finish(False)
            return False, failures, ""
        if not formula_mode:
            mode = "off" if args.yes else configure_formula_mode(questions)
        else:
            mode = formula_mode

        if not args.yes:
            try:
                answer = prompt_input(
                    "Tiếp tục chạy pipeline (bắt đầu gọi API)? [y/N]: "
                ).strip().lower()
            except EOFError:
                print()
                print("Không có dữ liệu tương tác; dừng trước khi gọi API.")
                raise SystemExit(1)
            answer = _fix_surrogates(answer)
            if answer not in {"y", "yes", "có", "co"}:
                print(f"Bỏ qua {pdf_path.name} (không gọi API).")
                logger.finish(True)
                return False, failures, ""

        job = ExamJob(
            pdf_path, out_dir, subject, subject_label,
            mode, questions, file_key, source_hash, logger,
        )
        if not _notebook_gate(job, args.force, args.yes):
            logger.finish(True)
            return False, failures, ""
        print(
            f"\n▶ Bắt đầu pipeline tuần tự cho {pdf_path.name}: "
            "NotebookLM trước, solver sau.",
            flush=True,
        )
        failures, stop = await run_pipeline(
            [job],
            force=args.force,
            web_model=args.web_model,
            web_gem=args.web_gem,
            backend=args.backend,
        )
        logger.finish(not failures and not stop)
        return True, failures, stop
    except Exception as exc:
        logger.exception(exc)
        logger.finish(False)
        raise
    finally:
        if not logger._finished:
            logger.finish(False)
        restore_logger(token)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Giải đề y khoa theo pipeline 5 bước và xuất JSON Isolde."
    )
    parser.add_argument("--in", dest="input_path", nargs="*")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--subject", default="")
    parser.add_argument("--formula-mode", choices=("calc_only", "all", "off"), default="")
    parser.add_argument("--yes", action="store_true", help="Bỏ gate xác nhận và prompt subject.")
    parser.add_argument("--web-model", default="")
    parser.add_argument("--web-gem", default="")
    parser.add_argument("--force", action="store_true", help="Bỏ qua cache Step 2, 3 và 4.")
    parser.add_argument(
        "--backend",
        choices=("auto", "web"),
        default="auto",
        help="Chọn web để ép Gemini Web; mặc định dùng Gemini API → Gemini Web (DeepSeek chỉ khi DEEPSEEK_giai_de=true).",
    )
    parser.add_argument(
        "--deepseek",
        action="store_true",
        help="Bật DeepSeek giải đề (tương đương DEEPSEEK_giai_de=true; mặc định tắt).",
    )
    parser.add_argument(
        "--no-ai-review",
        action="store_true",
        help="Tắt bước AI (Gemini Flash) rà soát lỗi ở preprocessor.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Hiển thị chi tiết log nội bộ (mặc định chỉ hiển thị trạng thái ngắn gọn).",
    )
    return parser.parse_args()


def _can_prompt_for_input() -> bool:
    return bool(
        getattr(sys.stdin, "isatty", lambda: False)()
        and getattr(sys.stdout, "isatty", lambda: False)()
        and not os.getenv("CI")
    )


def _validate_exam_inputs(paths: list[Path], supported: tuple[str, ...]) -> list[Path]:
    from src.core import ui

    valid_paths: list[Path] = []
    use_spinner = _can_prompt_for_input() and len(paths) <= 3
    for path in paths:
        if use_spinner:
            with ui.path_status(f"Đang kiểm tra {path}"):
                time.sleep(0.15)
                valid, rejected = common.validate_paths([path], kind="any", exts=supported)
        else:
            valid, rejected = common.validate_paths([path], kind="any", exts=supported)
        if valid:
            ui.path_result(valid[0], valid=True)
            valid_paths.append(valid[0])
        else:
            path_text, reason = rejected[0] if rejected else (str(path), "Đường dẫn không hợp lệ")
            ui.path_result(
                path_text,
                valid=False,
                detail="File not founded" if reason == "Đường dẫn không tồn tại" else reason,
            )
    return valid_paths


def _resolve_exam_inputs(cli_values) -> tuple[list[Path], bool]:
    supported = (".pdf", ".md", ".txt", ".docx")
    defaults, default_is_default = common.resolve_inputs(
        "giai_de_input", DEFAULT_INPUT, None
    )
    prompted_selection = False
    if cli_values is None and _can_prompt_for_input():
        selected = common.prompt_dropped_paths(
            "Chọn file hoặc thư mục đề thi:",
            "any",
            supported,
            True,
            " | ".join(map(str, defaults)),
        )
        if selected is None:
            paths, in_default = defaults, default_is_default
        elif not selected:
            print("Không có đường dẫn hợp lệ được chọn; dừng trước khi xử lý.")
            raise SystemExit(1)
        else:
            paths, in_default = selected, False
            prompted_selection = True
    else:
        paths, in_default = common.resolve_inputs(
            "giai_de_input", DEFAULT_INPUT, cli_values
        )

    if not paths:
        print("Không có đường dẫn input được cấu hình cho đề thi.")
        print(f"Hãy chọn thư mục hoặc thêm giai_de_input trong config/dir.txt (mặc định: {DEFAULT_INPUT.resolve()}).")
        raise SystemExit(1)
    validated = paths if prompted_selection else _validate_exam_inputs(paths, supported)
    if not validated:
        print("Không có đường dẫn input hợp lệ; dừng trước khi xử lý.")
        print(f"Hãy kiểm tra đường dẫn trong config/dir.txt hoặc chọn lại; mặc định: {DEFAULT_INPUT.resolve()}.")
        raise SystemExit(1)
    return validated, in_default


def _scan_exam_inputs(input_paths: list[Path], supported: tuple[str, ...]) -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    for input_path in input_paths:
        if input_path.is_file():
            candidates = [input_path]
        else:
            files = sorted(
                (path for path in input_path.rglob("*") if path.is_file()),
                key=lambda path: str(path).casefold(),
            )
            if not files:
                print(f"Thư mục rỗng: {input_path}")
            else:
                print(f"Các file tìm thấy trong thư mục {input_path}:")
                for path in files:
                    print(f"  - {path}")
            candidates = [path for path in files if path.suffix.lower() in supported]
            if files and not candidates:
                print(f"Thư mục có file nhưng không có định dạng được hỗ trợ: {input_path}")
        for path in candidates:
            if path.suffix.lower() not in supported:
                continue
            identity = os.path.normcase(os.path.normpath(str(path.resolve())))
            if identity not in seen:
                seen.add(identity)
                found.append(path)
    return sorted(found, key=lambda path: str(path).casefold())


async def _main_async() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    _load_dotenv_best_effort()
    args = parse_args()
    if args.deepseek:
        os.environ["DEEPSEEK_giai_de"] = "true"
    _configure_deepseek()
    args.subject = _fix_surrogates(args.subject)
    supported = (".pdf", ".md", ".txt", ".docx")
    input_paths, in_default = _resolve_exam_inputs(args.input_path)
    out_dir, out_default = common.resolve_dir(
        "giai_de_output", DEFAULT_OUTPUT, str(args.out) if args.out else None
    )
    common.announce_default_dirs([
        ("giai_de_input", in_default, ", ".join(map(str, input_paths))),
        ("giai_de_output", out_default, out_dir),
    ])
    found = _scan_exam_inputs(input_paths, supported)
    if not found:
        print(f"Không tìm thấy file đề thi được hỗ trợ trong: {', '.join(map(str, input_paths))}")
        print(f"Hãy đặt file .pdf, .md, .txt hoặc .docx trong thư mục trên; mặc định: {DEFAULT_INPUT.resolve()}.")
        legacy_dir = ROOT_DIR / "de_thi"
        if legacy_dir.is_dir():
            print(f"Phát hiện thư mục đề thi cũ còn sót: {legacy_dir.resolve()}")
            print("Hãy di chuyển đề thi sang workspace/de_thi/ sau refactor.")
        raise SystemExit(1)

    pdfs = [p for p in found if p.suffix.lower() == ".pdf"]
    non_pdf = [p for p in found if p.suffix.lower() != ".pdf"]
    if non_pdf:
        print("Hiện pipeline giải đề chỉ xử lý file PDF.")
        print("Các file không phải PDF đã phát hiện:")
        for path in non_pdf:
            print(f"  - {path.resolve()}")
        print(f"Hãy đặt/copy đề thi dạng PDF vào: {DEFAULT_INPUT.resolve()}")
    if not pdfs:
        raise SystemExit(1)

    await common.log_active_notebook()
    formula_mode = args.formula_mode
    processed_count = 0
    failures: list[str] = []
    stop = ""
    for pdf_path in pdfs:
        if re.search(r"[\ud800-\udfff]", str(pdf_path)):
            print(f"⚠ Tên file/thư mục chứa byte không phải UTF-8: {pdf_path!r}")
        was_processed, file_failures, file_stop = await _process_exam_file(
            pdf_path, out_dir, args, formula_mode
        )
        processed_count += int(was_processed)
        failures.extend(file_failures)
        if file_stop:
            stop = file_stop
            break

    if not processed_count:
        print("Không có file nào để chạy.")
        raise SystemExit(0)

    if stop or failures:
        raise SystemExit(1)


def main() -> None:
    asyncio.run(_main_async())


if __name__ == "__main__":
    main()
