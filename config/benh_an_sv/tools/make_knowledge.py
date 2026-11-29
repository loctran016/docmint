#!/usr/bin/env python3
"""
make_knowledge.py — Tự động hóa pipeline chuẩn bị knowledge file.

Commands:
  check <name>    Kiểm tra knowledge/<name>.md, in các vấn đề cần sửa
  fix <name>      Tự động tách dấu ” + “ thành nhiều dòng (có backup)
  index <name>    Cập nhật INDEX.md cho checklists và knowledge
  all <name>      check → fix → check → index

Ví dụ:
  python tools/make_knowledge.py check dau-bung
  python tools/make_knowledge.py fix dau-bung
  python tools/make_knowledge.py all dau-bung
"""

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

# ---------- Paths ----------
ROOT = Path(__file__).resolve().parents[3]
SKILLS_DIR = ROOT / "config" / "benh_an_sv"
CHECKLISTS_DIR = SKILLS_DIR / "checklists"
KNOWLEDGE_DIR = SKILLS_DIR / "knowledge"
SOURCES_DIR = KNOWLEDGE_DIR / "sources"
CAUSES_FILE = CHECKLISTS_DIR / "CAUSES.md"
CHECKLISTS_INDEX = CHECKLISTS_DIR / "INDEX.md"
KNOWLEDGE_INDEX = KNOWLEDGE_DIR / "INDEX.md"
KIEM_TRA_TOOL = SKILLS_DIR / "tools" / "kiem_tra_kien_thuc.py"

# ---------- Patterns ----------
PATTERN_SPLIT = re.compile(r"”\s*\+\s*“")           # dấu + do mình tự thêm
PATTERN_QUOTE = re.compile(r"“([^”]+)”")            # trích nguyên văn
PATTERN_CAUSE_CODE = re.compile(r"^\|\s*([A-Z][A-Z0-9\-]+)\s*\|", re.MULTILINE)
PATTERN_KNOWLEDGE_HEADER = re.compile(r"^##\s+([A-Z][A-Z0-9\-]+)\s*—", re.MULTILINE)
PATTERN_ID_IN_ROW = re.compile(r"^\|\s*(KN-[A-Z]+-[A-Za-z0-9_]+@[A-Za-z0-9\-]+)\s*\|")
VALID_LOAI = {"G", "C", "L", "IN", "LY", "CPL"}
VALID_NGUON = {"BS", "TC", "K", "CLS"}

# ---------- Helpers ----------
def load_file(path: Path) -> str:
    if not path.exists():
        sys.exit(f"✗ Không tìm thấy: {path}")
    return path.read_text(encoding="utf-8")

def save_file(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")

def parse_row(line: str):
    """Parse markdown row. Return (cells, is_table_row)."""
    if not line.strip().startswith("|") or not line.strip().endswith("|"):
        return None
    parts = line.split("|")
    if len(parts) < 3:
        return None
    return [p.strip() for p in parts[1:-1]]

def rebuild_row(cells) -> str:
    return "| " + " | ".join(cells) + " |"

def split_id_with_suffix(id_str: str, n: int) -> str:
    """KN-DB-B03@CHUNG + 1 → KN-DB-B03_1@CHUNG"""
    if "@" in id_str:
        base, cause = id_str.split("@", 1)
        return f"{base}_{n}@{cause}"
    return f"{id_str}_{n}"

def read_frontmatter(path: Path) -> dict:
    content = load_file(path)
    if not content.startswith("---"):
        return {}
    end = content.find("\n---", 3)
    if end == -1:
        return {}
    fm = content[3:end].strip()
    result = {}
    for line in fm.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            result[k.strip()] = v.strip()
    return result


def _upsert_index_row(
    index_path: Path,
    header: list[str],
    row: list[str],
    key_column: int,
    key: str,
) -> None:
    if not index_path.exists():
        content = (
            f"# INDEX\n\n| {' | '.join(header)} |\n"
            f"|{'|'.join('---' for _ in header)}|\n"
            f"| {' | '.join(row)} |\n"
        )
        save_file(index_path, content)
        print(f"  ✓ Đã tạo {index_path.relative_to(ROOT)}")
        return

    lines = load_file(index_path).splitlines()
    header_index = next(
        (i for i, line in enumerate(lines) if parse_row(line) == header),
        None,
    )
    if header_index is None or header_index + 1 >= len(lines):
        raise ValueError(f"Không tìm thấy bảng INDEX hợp lệ trong {index_path}")

    separator_index = header_index + 1
    for i in range(separator_index + 1, len(lines)):
        cells = parse_row(lines[i])
        if cells is None:
            break
        if len(cells) == len(row) and cells[key_column] == key:
            lines[i] = rebuild_row(row)
            save_file(index_path, "\n".join(lines) + "\n")
            print(f"  ✓ Đã cập nhật dòng '{key}' trong {index_path.relative_to(ROOT)}")
            return

    lines.insert(separator_index + 1, rebuild_row(row))
    save_file(index_path, "\n".join(lines) + "\n")
    print(f"  ✓ Đã thêm dòng '{key}' vào {index_path.relative_to(ROOT)}")


# ---------- Commands ----------
def cmd_check(name: str) -> int:
    """Kiểm tra knowledge/<name>.md. Return 0 nếu OK, 1 nếu có vấn đề."""
    knowledge_path = KNOWLEDGE_DIR / f"{name}.md"
    checklist_path = CHECKLISTS_DIR / f"{name}.md"

    if not knowledge_path.exists():
        print(f"✗ Không tìm thấy: {knowledge_path}")
        return 1

    content = load_file(knowledge_path)
    lines = content.splitlines()

    issues = {
        "split_needed": [],   # (id, line_num) có ” + “
        "missing_codes": set(),
        "duplicate_ids": [],
        "invalid_loai": [],
        "invalid_nguon": [],
    }

    # Scan
    seen_ids = set()
    used_codes = set()
    for i, line in enumerate(lines, 1):
        cells = parse_row(line)
        if cells is None:
            continue
        if all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
            continue

        m_id = PATTERN_ID_IN_ROW.match(line)
        if m_id:
            id_str = m_id.group(1)
            if id_str in seen_ids:
                issues["duplicate_ids"].append((id_str, i))
            seen_ids.add(id_str)

        # Check ” + “ trong cột trích dẫn (cột cuối)
        if len(cells) >= 7 and m_id:
            trich_dan = cells[-1]
            if PATTERN_SPLIT.search(trich_dan):
                id_str = m_id.group(1)
                issues["split_needed"].append((id_str, i))

            # Check Loại (cột 3, index 2)
            loai = cells[2] if len(cells) > 2 else ""
            if loai not in VALID_LOAI and loai != "Loại":
                issues["invalid_loai"].append((id_str, loai, i))

            # Check Nguồn dữ kiện (cột 2, index 1)
            nguon_dk = cells[1] if len(cells) > 1 else ""
            if nguon_dk not in VALID_NGUON and nguon_dk != "Nguồn dữ kiện":
                issues["invalid_nguon"].append((id_str, nguon_dk, i))

    # Codes used in headers
    for m in PATTERN_KNOWLEDGE_HEADER.finditer(content):
        used_codes.add(m.group(1))

    # Codes in CAUSES
    if CAUSES_FILE.exists():
        causes_content = load_file(CAUSES_FILE)
        known_codes = set(PATTERN_CAUSE_CODE.findall(causes_content))
    else:
        known_codes = set()

    issues["missing_codes"] = used_codes - known_codes - {"CHUNG", "N01", "NGUYÊN"}  # bỏ qua khối đặc biệt

    # ---------- In report ----------
    print(f"\n{'='*60}")
    print(f"CHECK: knowledge/{name}.md")
    print(f"{'='*60}")

    total = 0

    print(f"\n[1] Dòng có pattern '” + “' cần tách: {len(issues['split_needed'])}")
    for id_str, ln in issues["split_needed"][:20]:
        print(f"    - {id_str}  (dòng {ln})")
    if len(issues["split_needed"]) > 20:
        print(f"    ... và {len(issues['split_needed']) - 20} dòng khác")
    total += len(issues["split_needed"])

    print(f"\n[2] Mã chưa có trong CAUSES.md: {len(issues['missing_codes'])}")
    for code in sorted(issues["missing_codes"]):
        print(f"    - {code}")
    if issues["missing_codes"]:
        print(f"\n    → Copy các mã trên vào checklists/CAUSES.md (đúng nhóm)")
    total += len(issues["missing_codes"])

    print(f"\n[3] ID trùng lặp: {len(issues['duplicate_ids'])}")
    for id_str, ln in issues["duplicate_ids"][:10]:
        print(f"    - {id_str}  (dòng {ln})")
    total += len(issues["duplicate_ids"])

    print(f"\n[4] Giá trị Loại không hợp lệ: {len(issues['invalid_loai'])}")
    for id_str, val, ln in issues["invalid_loai"][:10]:
        print(f"    - {id_str}  Loại='{val}'  (dòng {ln})")
    total += len(issues["invalid_loai"])

    print(f"\n[5] Giá trị Nguồn dữ kiện không hợp lệ: {len(issues['invalid_nguon'])}")
    for id_str, val, ln in issues["invalid_nguon"][:10]:
        print(f"    - {id_str}  Nguồn='{val}'  (dòng {ln})")
    total += len(issues["invalid_nguon"])

    # File nguồn
    source_path = SOURCES_DIR / f"{name}.txt"
    if not source_path.exists():
        # Tìm file bắt đầu bằng name
        candidates = list(SOURCES_DIR.glob(f"{name}*.txt")) if SOURCES_DIR.exists() else []
        if candidates:
            source_path = candidates[0]
            print(f"\n[6] File nguồn: {source_path.relative_to(ROOT)} ✓")
        else:
            print(f"\n[6] File nguồn: KHÔNG TÌM THẤY (cần tạo knowledge/sources/{name}*.txt)")
            total += 1
    else:
        print(f"\n[6] File nguồn: {source_path.relative_to(ROOT)} ✓")

    # Gọi tool kiểm tra trích dẫn
    if source_path.exists() and KIEM_TRA_TOOL.exists() and CAUSES_FILE.exists():
        print(f"\n[7] Chạy tool kiểm tra trích dẫn...")
        print(f"{'-'*60}")
        result = subprocess.run(
            [sys.executable, str(KIEM_TRA_TOOL), str(knowledge_path),
             "--nguon", str(source_path),
             "--causes", str(CAUSES_FILE)],
            capture_output=True, text=True
        )
        print(result.stdout or "(không có output)")
        if result.stderr:
            print("STDERR:", result.stderr)
        if result.returncode != 0:
            total += 1

    print(f"\n{'='*60}")
    if total == 0:
        print("✓ File KHÔNG có vấn đề. Sẵn sàng chuyển trạng thái NHAP → DA_RA_SOAT.")
        return 0
    else:
        print(f"✗ Có {total} vấn đề cần xử lý. Chạy 'fix' cho lỗi tự động được.")
        return 1


def cmd_fix(name: str) -> int:
    """Tự động tách dấu '” + “' thành nhiều dòng. Có backup."""
    knowledge_path = KNOWLEDGE_DIR / f"{name}.md"
    if not knowledge_path.exists():
        print(f"✗ Không tìm thấy: {knowledge_path}")
        return 1

    content = load_file(knowledge_path)
    lines = content.splitlines()
    new_lines = []
    fixed_count = 0

    for line in lines:
        cells = parse_row(line)
        if cells is None or len(cells) < 7:
            new_lines.append(line)
            continue

        trich_dan = cells[-1]
        if not PATTERN_SPLIT.search(trich_dan):
            new_lines.append(line)
            continue

        # Có pattern ” + “ → tách
        m_id = PATTERN_ID_IN_ROW.match(line)
        if not m_id:
            new_lines.append(line)
            continue

        id_str = m_id.group(1)
        quotes = PATTERN_QUOTE.findall(trich_dan)
        if len(quotes) < 2:
            new_lines.append(line)
            continue

        # Tạo N dòng mới
        for n, q in enumerate(quotes, 1):
            new_cells = cells[:]
            new_cells[0] = split_id_with_suffix(id_str, n)
            new_cells[-1] = f"“{q}”"
            new_lines.append(rebuild_row(new_cells))
        fixed_count += 1

    if fixed_count == 0:
        print(f"✓ Không có dòng nào cần tách.")
        return 0

    # Backup
    backup = knowledge_path.with_suffix(".md.bak")
    shutil.copy2(knowledge_path, backup)

    save_file(knowledge_path, "\n".join(new_lines) + "\n")
    print(f"✓ Đã tách {fixed_count} dòng có pattern '” + “' thành nhiều dòng.")
    print(f"  Backup: {backup.relative_to(ROOT)}")
    print(f"  → Chạy lại 'check' để xác nhận.")
    return 0


def cmd_index(name: str) -> int:
    """Cập nhật INDEX.md cho checklists và knowledge."""
    checklist_path = CHECKLISTS_DIR / f"{name}.md"
    knowledge_path = KNOWLEDGE_DIR / f"{name}.md"

    if not checklist_path.exists():
        print(f"✗ Không tìm thấy: {checklist_path}")
        return 1

    fm_checklist = read_frontmatter(checklist_path)
    fm_knowledge = read_frontmatter(knowledge_path) if knowledge_path.exists() else {}

    trieu_chung = fm_checklist.get("trieu_chung", name)
    nhom_nguyen_nhan = fm_checklist.get("nhom_nguyen_nhan", "?")
    trang_thai = fm_knowledge.get("trang_thai", "NHAP")
    nguon = fm_knowledge.get("nguon", fm_checklist.get("nguon", "?"))

    _upsert_index_row(
        CHECKLISTS_INDEX,
        ["Triệu chứng / chủ đề", "File", "Nhóm nguyên nhân (theo checklist gốc)", "Trạng thái"],
        [trieu_chung, checklist_path.name, nhom_nguyen_nhan, fm_checklist.get("trang_thai_the", "NHAP")],
        1,
        checklist_path.name,
    )
    _upsert_index_row(
        KNOWLEDGE_INDEX,
        ["Triệu chứng", "File kiến thức", "Checklist", "Nguồn sách", "Trạng thái"],
        [trieu_chung, knowledge_path.name, f"../checklists/{checklist_path.name}", nguon, trang_thai],
        1,
        knowledge_path.name,
    )
    return 0


def cmd_all(name: str) -> int:
    """check → fix → check → index."""
    print(f"\n{'#'*60}")
    print(f"# KNOWLEDGE PIPELINE: {name}")
    print(f"{'#'*60}\n")

    print(">>> BƯỚC 1: CHECK ban đầu")
    rc1 = cmd_check(name)

    if rc1 != 0:
        print("\n>>> BƯỚC 2: FIX các lỗi tự động được")
        cmd_fix(name)

        print("\n>>> BƯỚC 3: CHECK lại sau fix")
        rc2 = cmd_check(name)
    else:
        rc2 = 0

    if rc2 == 0:
        print("\n>>> BƯỚC 4: Cập nhật INDEX")
        rc_index = cmd_index(name)
        if rc_index != 0:
            rc2 = rc_index
    else:
        print("\n>>> BƯỚC 4: Chưa cập nhật INDEX vì kiểm tra còn lỗi.")

    print(f"\n{'#'*60}")
    if rc2 == 0:
        print("# ✓ HOÀN TẤT — không còn vấn đề tự động phát hiện được")
        print("# Việc còn lại: duyệt cột Loại, duyệt [mã suy ra]/CPL, đổi NHAP→DA_RA_SOAT")
    else:
        print(f"# ⚠ Còn vấn đề — xem output ở BƯỚC 3 để sửa thủ công")
    print(f"{'#'*60}\n")
    return rc2


# ---------- Main ----------
def main():
    parser = argparse.ArgumentParser(description="Quản lý knowledge file cho bệnh án sinh viên")
    parser.add_argument("command", choices=["check", "fix", "index", "all"],
                        help="Command cần chạy")
    parser.add_argument("name", help="Tên triệu chứng (vd: dau-bung)")
    args = parser.parse_args()

    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", args.name):
        parser.error("Tên triệu chứng phải là slug chữ thường, số và dấu gạch ngang.")

    commands = {
        "check": cmd_check,
        "fix": cmd_fix,
        "index": cmd_index,
        "all": cmd_all,
    }
    sys.exit(commands[args.command](args.name))


if __name__ == "__main__":
    main()
