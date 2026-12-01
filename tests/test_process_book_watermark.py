from PIL import Image
import pymupdf as fitz

from src.ingest.process_book import (
    DEFAULT_WATERMARK_PATTERNS,
    enhance_image,
    render_page,
    strip_watermark_lines,
)


def test_strip_watermark_lines_keeps_book_text_with_matching_words():
    text = (
        "**Y THƯ QUÁN**\n"
        "y thu quan\n"
        "TÀI LIỆU ÔN THI NỘI TRÚ - SAU ĐẠI HỌC\n"
        "Nội dung có logo Y THƯ QUÁN ở giữa trang.\n"
    )

    assert strip_watermark_lines(text, DEFAULT_WATERMARK_PATTERNS) == (
        "Nội dung có logo Y THƯ QUÁN ở giữa trang.\n"
    )


def test_white_point_maps_watermark_gray_to_white_and_preserves_dark_text():
    image = Image.new("L", (4, 1))
    image.putdata([0, 95, 190, 255])

    enhanced = enhance_image(image, 1.0, False, False, wm_white=190)

    assert list(enhanced.tobytes()) == [0, 128, 255, 255]


def test_white_point_is_skipped_for_dark_pages():
    image = Image.new("L", (4, 1))
    image.putdata([0, 40, 100, 140])

    with_watermark_setting = enhance_image(image.copy(), 1.0, False, True, wm_white=190)
    disabled = enhance_image(image.copy(), 1.0, False, True, wm_white=0)

    assert with_watermark_setting.tobytes() == disabled.tobytes()


def test_render_page_saves_processed_debug_jpeg(tmp_path):
    doc = fitz.open()
    page = doc.new_page(width=72, height=72)
    page.insert_text((10, 30), "Watermark test")
    debug_path = tmp_path / ".debug" / "p00001.jpg"

    image_bytes, _ = render_page(
        doc, 0, dpi=72, contrast=1.0, autocontrast=False,
        dark_threshold=0, wm_white=190, debug_path=debug_path,
    )

    assert debug_path.read_bytes() == image_bytes
    with Image.open(debug_path) as debug_image:
        assert debug_image.format == "JPEG"
    doc.close()
