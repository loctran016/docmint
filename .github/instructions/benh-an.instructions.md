---
applyTo: "benh_an_sv/**"
---
# Quy tắc xử lý Bệnh án (medi_his & diseases & knowledge)

## 1. Quy trình tương tác (Chat -> Diff -> Duyệt)
- Khi người dùng chat yêu cầu sửa, bạn KHÔNG tự động ghi đè file.
- Bạn phải xuất ra `git diff` (hoặc code block hiển thị dòng thêm/xóa). Người dùng đồng ý mới ghi.
- Riêng `cases/*.md`: sau khi người dùng đồng ý cập nhật, xuất toàn bộ file (không cần diff).

## 2. Phân vai thư mục
- `cases/`: Hồ sơ trạng thái từng ca bệnh qua nhiều ngày (dữ kiện, mục cần hỏi thêm, biện luận, CLS, nhật ký).
- `medi_his/`: Dùng để hỏi bệnh và suy luận hàng ngày (Tiếp cận lâm sàng + Bảng nguyên nhân trích xuất).
- `knowledge/`: Chứa nguồn tài liệu thô, guideline (chia 4 khoa: nội, ngoại, sản, nhi). Chỉ đọc khi người dùng yêu cầu "Giải thích sâu", "Trích dẫn nguồn". Phải đọc `knowledge/README.md` để điều hướng.
- `diseases/<khoa>/`: Thẻ bệnh (Tiêu chuẩn chẩn đoán, Phân độ bệnh, CLS xác định/loại trừ).

## 3. Nguyên tắc Phân độ & Chẩn đoán
- Phân độ VẤN ĐỀ (mMRC, VAS) -> `medi_his/`. Phân độ BỆNH (NYHA, CURB-65) -> `diseases/`. Không code Python tính phân độ, AI tự suy luận từ tiêu chí.
- Sơ bộ = cần CLS xác định. Phân biệt = cần CLS loại trừ. Không chốt xác định trước CLS.
- Bệnh nội/ngoại dùng chung 1 thẻ bệnh.
