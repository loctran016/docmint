import json

from src.llm.benh_an_sv import Config, run_pipeline


def test_pipeline_adds_knowledge_to_later_stages_and_meta(tmp_path):
    skills_dir = tmp_path / "skills"
    checklists_dir = skills_dir / "checklists"
    knowledge_dir = skills_dir / "knowledge"
    checklists_dir.mkdir(parents=True)
    knowledge_dir.mkdir()
    (checklists_dir / "INDEX.md").write_text(
        "| Triệu chứng | File |\n|---|---|\n| Đau ngực | dau-nguc.md |\n| Khó thở | kho-tho.md |\n",
        encoding="utf-8",
    )
    (checklists_dir / "CAUSES.md").write_text("Nguyên nhân\n", encoding="utf-8")
    (checklists_dir / "dau-nguc.md").write_text("Checklist đau ngực\n", encoding="utf-8")
    (checklists_dir / "kho-tho.md").write_text("Checklist khó thở\n", encoding="utf-8")
    (knowledge_dir / "dau-nguc.md").write_text(
        "---\ntrang_thai: NHAP\n---\nKiến thức đau ngực\n",
        encoding="utf-8",
    )
    for _, folder in (
        ("01_trich_xuat", "benh-an-trich-xuat"),
        ("02_ma_tran", "benh-an-ma-tran-nguyen-nhan"),
        ("03_kham", "benh-an-kham-lam-sang"),
    ):
        skill_dir = skills_dir / "skills" / folder
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text("Skill\n", encoding="utf-8")

    case_path = tmp_path / "case.txt"
    case_path.write_text("Bệnh án kiểm thử\n", encoding="utf-8")
    messages = []

    def fake_llm(system, user, *, effort):
        messages.append(user)
        return "Kết quả"

    warnings = []
    result = run_pipeline(
        case_path,
        tmp_path / "output",
        symptoms=["Đau ngực", "Khó thở"],
        cfg=Config(skills_dir=skills_dir, resume=False),
        llm=fake_llm,
        on_progress=warnings.append,
    )

    assert "chưa có kiến thức cho Khó thở" in warnings
    assert "<KIEN_THUC file=\"dau-nguc.md\">" not in messages[0]
    for message in messages[1:]:
        assert message.index("</CHECKLIST>") < message.index("<KIEN_THUC file=\"dau-nguc.md\">")
        assert "Kiến thức đau ngực" in message
        assert "trang_thai: NHAP" not in message

    meta = json.loads((result.out_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["knowledge_status"] == {"dau-nguc.md": "NHAP"}

    bundle = result.files["04_gui_claude"].read_text(encoding="utf-8")
    assert "<KIEN_THUC file=\"dau-nguc.md\">" in bundle
    assert "Kiến thức đau ngực" in bundle
