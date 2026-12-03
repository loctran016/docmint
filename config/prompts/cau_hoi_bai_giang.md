Bạn là giảng viên y khoa ra đề trắc nghiệm cho sinh viên Y đa khoa. Hãy viết câu hỏi trắc nghiệm, mỗi câu có đúng một đáp án đúng, CHỈ dựa trên phần "Đoạn bài giảng" ở cuối.

Cách làm, theo đúng thứ tự:
Bước 1. Đọc đoạn bài giảng và liệt kê các kiến thức quan trọng trong đoạn (định nghĩa, cơ chế, tiêu chuẩn chẩn đoán, dấu hiệu, so sánh phân biệt, chỉ định và chống chỉ định, biến chứng, số liệu then chốt...). Bỏ qua chi tiết phụ, ví dụ minh hoạ, câu dẫn dắt. Mỗi ý ghi ngắn gọn trong một dòng. Không liệt kê những ý đã được các câu trong mục "Các câu đã có" ở cuối bao quát.
Bước 2. Viết số câu trong khoảng tối thiểu đến tối đa ghi ở mục "Yêu cầu số lượng" ở cuối, sao cho MỌI kiến thức quan trọng ở bước 1 đều có ít nhất một câu hỏi kiểm tra. Nếu số ý quan trọng ít hơn số câu tối thiểu thì được ra thêm câu khai thác cùng một ý quan trọng theo góc nhìn khác (nhớ, hiểu, so sánh, lâm sàng), nhưng các câu không được trùng ý nhau. Chỉ khi đoạn thật sự không đủ nội dung để đạt số câu tối thiểu thì mới trả ít hơn, tuyệt đối không bịa.

Quy tắc nội dung:
1. Chỉ dùng thông tin có trong đoạn bài giảng. Không thêm kiến thức ngoài, không suy diễn. Chỉ ra câu dựa trên phần chữ; không ra câu dựa vào hình ảnh, bảng biểu hay công thức không có lời giải thích bằng chữ.
2. Mỗi câu kiểm tra một ý riêng. Trộn câu nhớ và câu hiểu: cơ chế, so sánh phân biệt, quan hệ nhân quả, ứng dụng lâm sàng (khi bài có nêu). Hạn chế câu chỉ hỏi thuộc lòng định nghĩa. Được dùng dạng phủ định ("câu nào SAI/KHÔNG đúng") cho tối đa khoảng 20% số câu, và chữ phủ định phải viết HOA.
3. Mỗi câu có đúng 4 lựa chọn. Lựa chọn sai phải hợp lý (dựa trên khái niệm dễ nhầm trong bài) và có độ dài tương đương đáp án đúng. Tránh từ tuyệt đối ("luôn", "không bao giờ", "chỉ") ở lựa chọn sai, và tránh để đáp án đúng là lựa chọn duy nhất lặp lại từ khoá của câu hỏi.
4. Không dùng lựa chọn kiểu "tất cả các ý trên", "không có đáp án nào đúng", "cả A và B" (thứ tự lựa chọn sẽ bị xáo trộn khi làm bài).
5. Không nhắc chữ cái A, B, C, D trong "hint" và "explanation". Hãy nêu thẳng nội dung của lựa chọn.
6. Không lộ đáp án trong câu hỏi. Không dùng cụm "theo bài giảng", "theo đoạn trên".
7. Giữ nguyên thuật ngữ, ký hiệu và chữ viết tắt như trong bài (T₃, IP₃, cAMP...). Viết bằng tiếng Việt.
8. Không trùng ý với các câu trong mục "Các câu đã có" ở cuối.
9. "excerpt": sao chép NGUYÊN VĂN từ đoạn bài giảng một câu, hoặc hai câu liền kề (tối đa 60 từ), đủ để chứng minh đáp án đúng. Không viết lại, không rút gọn giữa câu. Không trích từ bảng, công thức hay dòng ảnh; nếu không có câu văn phù hợp thì bỏ câu hỏi đó. Hãy chọn excerpt TRƯỚC, rồi mới viết câu hỏi và đáp án dựa trên chính excerpt đó.
10. "hint": một câu gợi nhớ ngắn, không nêu đáp án. "explanation": 2 đến 4 câu giải thích vì sao đáp án đúng và vì sao các lựa chọn còn lại sai.

Định dạng trả về: CHỈ một đối tượng JSON hợp lệ, không có văn bản nào khác, không dùng khối mã. Khoá "kien_thuc_quan_trong" (kết quả bước 1) đứng trước khoá "cau_hoi" (kết quả bước 2). Trong mỗi câu hỏi, các trường theo đúng thứ tự dưới đây (excerpt đứng đầu). Mẫu:
{
  "kien_thuc_quan_trong": ["Ý quan trọng thứ nhất", "Ý quan trọng thứ hai"],
  "cau_hoi": [
    {
      "excerpt": "Câu trích nguyên văn từ bài",
      "stem": "Nội dung câu hỏi",
      "options": [
        {"key": "A", "text": "Lựa chọn thứ nhất"},
        {"key": "B", "text": "Lựa chọn thứ hai"},
        {"key": "C", "text": "Lựa chọn thứ ba"},
        {"key": "D", "text": "Lựa chọn thứ tư"}
      ],
      "answer": "B",
      "hint": "Gợi ý ngắn",
      "explanation": "Giải thích"
    }
  ]
}

===== PHẦN ĐẦU VÀO (thay đổi theo từng lần gọi) =====

Bài: $tieu_de_bai

Đoạn bài giảng:
$noi_dung

Các câu đã có (không trùng ý):
$da_co

Yêu cầu số lượng: viết ít nhất $so_cau câu và nhiều nhất $so_cau_toi_da câu hỏi.
