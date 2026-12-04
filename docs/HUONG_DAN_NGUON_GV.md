# Gói "Nguồn giảng viên": transcript, slide, tải nguồn, giảng theo nguồn

Gói này đã được ghép vào toolkit (bổ sung, không ghi đè file nào của toolkit). Mục tiêu: mỗi môn học là một notebook NotebookLM riêng, nạp ba loại nguồn, rồi giảng bài / kiểm tra note **chỉ dựa trên nguồn đã chọn**.

> **Tình trạng kiểm tra:** code được rà cú pháp và tên hàm tĩnh, **chưa chạy thật** (không có key Gemini, tài khoản NotebookLM, GitHub Actions). Bạn chạy thử từng bước ở mục 5 rồi báo lỗi để cùng sửa.

## 1. Luồng tổng

```
INPUT (chuẩn bị nguồn)                              OUTPUT (khai thác từ notebook)
────────────────────────────────────────            ───────────────────────────────────
[SGK]   Sách → Markdown (process_book.py, đã có)    Giảng bài: sách / giảng viên / cả hai
[GV]    Video bài giảng → transcript .md            Kiểm tra note của bạn
[SLIDE] Slide (.pptx/.pdf) → .md có mô tả sơ đồ     Quiz, flashcards, mindmap, infographic
Tài liệu ngoài (y văn, Ninja Nerd...): tự học, không tự động hoá
```

Vì sao như vậy:

- NotebookLM đọc chữ tốt, đọc sơ đồ kém, nên mọi nguồn đều thành **Markdown thuần chữ**. Ảnh slide chỉ để bạn đọc trong Obsidian.
- **Quy ước tên nguồn là chìa khoá** nối input với output. Bước tải đặt tên có tiền tố; bước giảng chọn nguồn **thật sự** bằng `source_ids` theo tiền tố, nên "chỉ sách" hay "chỉ giảng viên" bị giới hạn ở tầng nguồn chứ không chỉ nhờ prompt.
- Transcript mặc định dùng Groq Whisper trên máy; có thể dùng phụ đề YouTube với `--backend subs`. Nếu bị ngắt, chạy lại để tiếp tục từ cache các đoạn đã chép xong.

## 2. Quy ước tên nguồn (bắt buộc nhất quán)

| Tiền tố   | Nội dung                    | Ví dụ                          |
| --------- | --------------------------- | ------------------------------ |
| `[SGK]`   | Sách giáo khoa Markdown     | `[SGK] Sinh lý học - Tiêu hoá` |
| `[GV]`    | Transcript bài giảng        | `[GV] Sinh lý gan`             |
| `[SLIDE]` | Slide bản `*.notebooklm.md` | `[SLIDE] Sinh lý gan`          |

`[GV]` và `[SLIDE]` được ghép với bài theo **tên**: nguồn `[GV] Sinh lý gan` khớp bài "Bài 5. Sinh lý gan" (so sánh không dấu, bỏ phần "Bài N."). Tên nguồn nên chứa tên bài. Muốn chỉ định tay, thêm `match=chuỗi` vào dòng của bài trong danh sách.

## 3. Các file trong gói

```
.github/workflows/transcribe.yml       Groq Whisper + Gemini trên Actions (cùng luồng với máy cá nhân)
.github/workflows/transcribe_faster_whisper.yml  bản Faster-Whisper cũ (CPU), chỉ để tham khảo
.github/workflows/giang_bai.yml        giảng bài / kiểm tra note từ Actions (tuỳ chọn, bấm từ iPhone)
input/transcripts/transcript_utils.py  yt-dlp, ffmpeg, cache STT thô; giữ hàm phụ đề .vtt cũ
input/transcripts/groq_stt.py          Groq Whisper (urllib, xoay key, whisper-large-v3 rồi turbo)
input/transcripts/build_transcript.py  Gemini làm sạch thuật ngữ y khoa (mode `clean`); còn mode cũ `subs`/`whisper`
src/ingest/transcripts/get_medical_transcript.py  bộ điều phối transcript
input/slides/slides_to_md.py           slide → Markdown bằng Gemini
src/ingest/upload_sources.py           tải .md lên notebook, đặt tên theo quy ước
output/prompts.py                      prompt tách riêng
src/notebook/ask_notebook.py           hỏi một bài / kiểm tra note, chọn nguồn theo tiền tố
output/giang_hang_loat.py              giảng hàng loạt từ giao_trinh.txt / giang_bai.txt
output/generate_artifacts.py           quiz, flashcards, mindmap, infographic theo nguồn
src/menus/menu_nguon_gv.py             menu phụ gom các việc trên
requirements_nguon_gv.txt, .env.nguon_gv.example, docs/HUONG_DAN_NGUON_GV.md
```

Các script chạy **từ thư mục gốc** bằng `uv run`, theo đường dẫn trong `src/`. Ví dụ: `uv run src/notebook/ask_notebook.py ...`.

`giang_hang_loat.py` và `upload_sources.py` dùng `common.py` của toolkit (đọc `giao_trinh.txt`, ID notebook, lưu `.md`, kiểu Obsidian).

## 4. Cài đặt

Mỗi script khai báo thư viện ở đầu file, nên chỉ cần `uv` (đã có trong toolkit) và chạy bằng `uv run đường/dẫn.py`. Muốn dùng pip: `pip install -r requirements_nguon_gv.txt`.

Công cụ hệ thống (không phải Python):

```bash
sudo apt install libreoffice-impress     # chỉ khi slide là .pptx/.ppt
# GitHub CLI (gh) + đăng nhập, chỉ khi dùng Whisper trên Actions:
gh auth login
```

Khoá Gemini: menu phụ mục `[8]`, hoặc tạo file `.env` ở thư mục gốc:

```
GEMINI_API_KEY=khóa_của_bạn
GEMINI_MODEL=gemini-3.8-flash,gemini-3.6-flash
```

Notebook: dùng `notebook_id.txt` của toolkit (menu chính mục Đặt ID notebook), hoặc `-n <id>`, hoặc biến `NOTEBOOKLM_NOTEBOOK`. Mỗi môn một notebook: đổi ID khi chuyển môn.

### Menu chính

Đã gắn sẵn mục **[6]** trong `menu.py` (bản đã có mục [5]). Cũng có thể chạy riêng: `uv run src/menus/menu_nguon_gv.py`.

### `.gitignore`

Thêm các dòng sau (hoặc dùng menu `[5]` → `[12]`, rồi bổ sung):

```
.env
/transcripts/
transcript_out/
slides_out/
giang_out/
```

## 5. Chạy thử theo thứ tự này

**A. Transcript (Groq Whisper + Gemini, cần `GROQ_API_KEYS`; `GEMINI_API_KEYS` để làm sạch thuật ngữ)**

```bash
uv run src/ingest/transcripts/get_medical_transcript.py --url "https://youtu.be/..." --lang vi
uv run src/ingest/transcripts/get_medical_transcript.py --url "https://www.youtube.com/playlist?list=..." --slides slide.notebooklm.md
```

Luồng Groq cần `GROQ_API_KEYS` và `ffmpeg`: yt-dlp tải audio → ffmpeg nén và cắt đoạn → Groq Whisper → cache thô → Gemini làm sạch thuật ngữ, dấu câu và đề mục → `workspace/transcripts/<tên video>.md`. Nếu bị ngắt, chạy lại sẽ dùng cache của các đoạn đã chép xong. Dùng `--upgrade-stt` để chép lại và bỏ cache cũ; `--no-clean` chỉ xuất bản thô, `--force` làm lại cả khi file kết quả đã có. Có thể chọn phụ đề YouTube bằng `--backend subs` thay cho Groq. Với video bị giới hạn độ tuổi, dùng cookie của trình duyệt/tài khoản YouTube đã đăng nhập và xác nhận tuổi (`--browser chrome` hoặc `--cookies cookies.txt`; trong menu có thể đặt `YT_COOKIES_BROWSER` hoặc `YT_COOKIES_FILE` trong `.env`). Nếu yt-dlp gặp lỗi do giới hạn video/IP, cũng có thể cấu hình cookie theo cách này.

**B. Slide**

```bash
uv run input/slides/slides_to_md.py "Sinh ly gan.pptx"        # hoặc .pdf
```

Ra `slides_out/<tên>/<tên>.md` (có ảnh, cho Obsidian) và `<tên>.notebooklm.md` (chỉ chữ, để tải lên NotebookLM). Bị ngắt thì chạy lại sẽ làm tiếp. Hãy thử trước với file nhỏ vài slide.

**C. Tải nguồn lên (xem trước bằng --dry-run)**

```bash
uv run src/ingest/upload_sources.py --prefix GV workspace/transcripts/ --dry-run
uv run src/ingest/upload_sources.py --prefix GV workspace/transcripts/
uv run src/ingest/upload_sources.py --prefix SLIDE slides_out/            # chỉ lấy *.notebooklm.md
uv run src/ingest/upload_sources.py --prefix SGK workspace/output_md/     # sách đã chuyển bằng process_book.py
uv run src/ingest/upload_sources.py --prefix SLIDE --merge-as "Sinh lý gan" slides_out/Gan1 slides_out/Gan2
```

Tiền tố nguồn là `[SGK]`, `[GV]` hoặc `[SLIDE]`. Trong menu, mặc định chọn `--dry-run` để xem kế hoạch; chọn không để tiếp tục tải thật. Nguồn trùng tên được bỏ qua khi chạy lại. Có thể dùng `--merge-as "Tên nguồn"` để gộp các file đầu vào thành một nguồn. Script đọc hạn mức nguồn từ tài khoản và cảnh báo khi sắp đầy (không ghi cứng con số).

**D. Giảng bài**

```bash
uv run src/notebook/ask_notebook.py ca_hai "Sinh lý gan"                 # một bài, in ra màn hình
uv run src/notebook/ask_notebook.py giaovien "Sinh lý gan" -o bai.md
uv run src/notebook/ask_notebook.py kiemtra_note "Sinh lý gan" --note note.txt
uv run output/giang_hang_loat.py ca_hai --test                      # hàng loạt: thử bài đầu
uv run output/giang_hang_loat.py ca_hai --obsidian --book "Sinh lý"
```

- Danh sách bài: `giang_bai.txt`, nếu trống thì `giao_trinh.txt` (định dạng của toolkit).
- Chế độ: `sach` (chỉ [SGK]), `giaovien` ([GV] + [SLIDE]), `ca_hai`, `kiemtra_note`.
- Hỏi mà không truyền `conversation_id` thì **nối** vào cuộc trò chuyện hiện tại. `--new` (một bài) / `--new-each` (hàng loạt) **xoá lịch sử chat, không khôi phục được**; mặc định tắt.
- Kết quả hàng loạt: `ket_qua/giang_bai_nguon/<chế độ>/NN - <tiêu đề>.md`.

**E. Quiz, flashcards, mindmap, infographic (một bài)**

```bash
uv run output/generate_artifacts.py quiz "Sinh lý gan" --source ca_hai --quantity more --difficulty medium
uv run output/generate_artifacts.py mindmap "Sinh lý gan" --source giaovien
```

Kết quả trong `ket_qua/artifacts_nguon/<loại>/`. Script tải đúng artifact vừa tạo (theo `artifact_id`). Hạn mức tạo nội dung tuỳ gói tài khoản.

**Menu phụ:** `uv run src/menus/menu_nguon_gv.py` gom các bước A đến E (hỏi từng thông tin, có chế độ `--dry-run`/`--test`).
Trong menu phụ, mục transcript cho phép chọn file audio đã tải sẵn hoặc video/playlist YouTube, kể cả đường dẫn có dấu tiếng Việt; vì vậy không cần tự gõ lệnh `get_medical_transcript.py --audio ...`. Có thể mở menu bằng `uv run src/menus/menu_nguon_gv.py`, `menu.sh`, `menu.cmd`, hoặc chọn mục `[6]` trong `menu.py`. Mục [6] Hỏi một bài và [7] Kiểm tra note giữ nguyên file kết quả trong `hoi_nguon` nếu file đã tồn tại; muốn tạo lại, đổi tên bài hoặc xoá file cũ. Mục [7] hỗ trợ note dài bằng cách chia thành nhiều phần và hiển thị nhãn các nguồn được chọn. Sau khi hoàn tất, cả hai mục quay lại menu.

## 6. GitHub Actions

1. Đẩy `.github/workflows/*.yml` lên repo GitHub của bạn, bật Actions.
2. **transcribe.yml** (Groq Whisper + Gemini): cần secret `GROQ_API_KEYS` và `GEMINI_API_KEYS`. Tải audio bằng yt-dlp trên máy local, đẩy các file `.m4a`/`.mp3` lên một GitHub Release, rồi bấm workflow và nhập tag Release cùng glob audio (mặc định `*.m4a`). Kết quả là artifact `medical-transcript`. GitHub Actions không truy cập YouTube.
3. **giang_bai.yml** (giảng bài từ iPhone, tuỳ chọn): tạo secret `NOTEBOOKLM_AUTH_JSON` = nội dung `storage_state.json` (đăng nhập bằng `notebooklm login`), và secret `NOTEBOOKLM_NOTEBOOK` (hoặc điền ID khi bấm chạy). Workflow kiểm tra đăng nhập trước khi chạy rồi tải kết quả về dạng artifact `giang-bai`. Cookie hết hạn thì cập nhật secret, khoảng 1 đến 2 tuần một lần. Nên dùng tài khoản Google riêng cho việc này.

## 7. Điểm chưa kiểm chứng

- **Tên model Gemini:** mặc định `gemini-3.8-flash,gemini-3.6-flash` theo trang model của Google tại thời điểm viết; có thể đã đổi. Dùng `uv run process_book.py --list-models`, rồi sửa `GEMINI_MODEL` trong `.env` cho khớp `process_book.py`. Script slide tự bỏ qua model không tồn tại hoặc hết quota ngày.
- **Audio cho Actions:** nên tải trên máy cá nhân rồi đưa lên GitHub Release; workflow chỉ nhận các định dạng audio được hỗ trợ và gửi chúng đến Groq Whisper.
- **Groq Whisper:** tên model `whisper-large-v3`, `whisper-large-v3-turbo` và định dạng gọi API (multipart, `verbose_json`) mình viết theo chuẩn OpenAI-compatible, chưa gọi Groq thật. Hạn mức miễn phí bạn nên tự kiểm tra. Whisper với video có nhiều khoảng lặng đôi khi sinh câu lặp hoặc chữ thừa; bước Gemini không tự phát hiện việc này.
- **Faster-Whisper (bản cũ):** chỉ còn trong `transcribe_faster_whisper.yml` và mode `whisper` của `build_transcript.py`; chưa được thử và có thể rất lâu trên CPU Actions.
- **Tìm lần chạy vừa kích hoạt:** `get_medical_transcript.py` so sánh danh sách run trước và sau khi kích hoạt thay vì lấy run mới nhất; vẫn có thể nhầm nếu bạn bấm nhiều lần cùng lúc.
- **Slide ẩn:** LibreOffice bỏ qua slide ẩn; code cũng bỏ slide ẩn khi lấy ghi chú. Nên thử trên một file thật; nếu số ghi chú khác số slide thì script bỏ qua ghi chú và báo.
- **Infographic:** tên tham số của `generate_infographic` (`orientation`...) không có trong tài liệu thư viện; script chỉ truyền tham số có thật trong hàm, nên có thể bỏ qua tuỳ chọn mà không báo lỗi.
- **Ghép bài với nguồn [GV]/[SLIDE] theo tên** là suy đoán dựa trên tên bài; nếu không khớp, dùng `match=` hoặc `--match`.
- **Giới hạn kích thước từng nguồn** của NotebookLM chưa kiểm chứng; script không khẳng định con số nào.
- Bản ghi phụ đề tự động có thể sai thuật ngữ y khoa; NotebookLM chỉ dựa vào chữ đã có, nên cần soát các bài quan trọng.

## 8. Debug

| Triệu chứng                                                 | Cách xử lý                                                                                                                                        |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Không có nguồn READY nào có tiền tố [...]`                 | Tên nguồn chưa đúng quy ước hoặc nguồn chưa xử lý xong. Xem danh sách nguồn trong NotebookLM, dùng `upload_sources.py` để tải lại với `--prefix`. |
| Giảng `giaovien` báo không tìm thấy nguồn [GV]/[SLIDE] khớp | Tên nguồn không chứa tên bài. Đổi tên nguồn, hoặc thêm `match=chuỗi` vào dòng bài, hoặc `--match`.                                                |
| `Chưa có ID notebook`                                       | Ghi ID vào `notebook_id.txt` (menu chính [18]) hoặc dùng `-n`.                                                                                    |
| Slide: `Thiếu LibreOffice`                                  | `sudo apt install libreoffice-impress`.                                                                                                           |
| Slide: `Không còn model nào dùng được`                      | Sửa `GEMINI_MODEL` theo `--list-models`, hoặc đợi quota ngày reset (checkpoint đã lưu, chạy lại là tiếp tục).                                     |
| Transcript: `Không thấy yt-dlp`                             | Chạy bằng `uv run ...` (tự cài) hoặc `pip install yt-dlp`.                                                                                        |
| Transcript: không kích hoạt được workflow                   | Workflow chưa được đẩy lên repo, chưa `gh auth login`, hoặc đang đứng sai thư mục repo.                                                           |
| Transcript: video YouTube bị giới hạn độ tuổi                  | Dùng cookie của tài khoản YouTube đã đăng nhập và xác nhận tuổi; cấu hình `YT_COOKIES_BROWSER` hoặc `YT_COOKIES_FILE` trong `.env`.                |
| Mục [6]/[7] báo file kết quả đã tồn tại                        | File cũ được giữ nguyên, không ghi đè. Đổi tên bài để tạo file khác hoặc tự xoá file cũ trước khi chạy lại.                                      |
| Actions: giảng bài báo phiên đăng nhập hết hạn              | Cập nhật secret `NOTEBOOKLM_AUTH_JSON`.                                                                                                           |
| `generate_*` lỗi / hết hạn mức                              | Hạn mức tạo nội dung tuỳ gói tài khoản. Chạy lại sau.                                                                                             |
| Câu trả lời lẫn nội dung bài trước                          | Hỏi nối vào cuộc trò chuyện cũ. Dùng `--new`/`--new-each` (xoá lịch sử chat, không khôi phục được).                                               |
| `src/menus/menu_nguon_gv.py` báo thiếu hàm trong `menu`     | `menu.py` của bạn là bản cũ; dùng bản có mục [5] (đã có `has_key`, `md_set_key`).                                                                 |

Khi báo lỗi, gửi: tên bước đang làm (ví dụ "C. upload slide"), dòng lệnh đã chạy, và **nguyên văn** thông báo lỗi (cả traceback).
