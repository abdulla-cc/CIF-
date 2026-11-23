from cif.alt.extractor import extract_page_images
from cif.eval.detection import serve
from cif.scan.axe import open_page


def test_extract_page_images(browser):
    with serve() as site_url:
        page = open_page(browser, f"{site_url}/gallery.html")
        images = extract_page_images(page, max_images=5)
        page.context.close()

        assert len(images) > 0
        assert len(images) <= 5
        for img in images:
            assert img.selector
            assert img.bytes_data
            assert img.mime_type == "image/png"
            assert img.width > 0
            assert img.height > 0
