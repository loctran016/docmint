# Hướng dẫn cho AI Agent (DSH)

`benh_an_sv/` là submodule độc lập (nguồn: https://github.com/loctran016/benh_an.git).
Khi làm việc bên trong, đọc thêm `benh_an_sv/AGENTS.md` và tuân thủ
`benh_an_sv/skills/benh-an-reasoning.md`.

Quy tắc tóm tắt khi làm việc với `benh_an_sv/`:
- KHÔNG dùng kiến thức ngoài repo; chỉ dùng `medi_his/`, `diseases/`, `knowledge/`.
- Luôn đọc/ghi file ca bệnh trong `benh_an_sv/cases/` để giữ trạng thái.
- Không bịa dữ kiện, chỉ liệt kê mục "Cần hỏi thêm".
- Với `cases/*.md`: xuất toàn bộ file sau khi sửa. Với `medi_his/`, `diseases/`, `knowledge/`: xuất diff để người dùng duyệt trước khi ghi.
- Không chốt chẩn đoán xác định khi chưa có CLS.
- Chạy bước kiểm chứng (Verification) trước khi trả kết quả.
