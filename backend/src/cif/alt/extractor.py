"""Extract images and their context from a live page DOM with safety and resource caps."""

from dataclasses import dataclass

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

MAX_PAGE_IMAGES = 8
MAX_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB


@dataclass
class PageImage:
    selector: str
    src: str
    alt: str
    has_alt: bool
    context: str
    mime_type: str
    bytes_data: bytes
    width: int
    height: int


EXTRACT_JS = """() => {
  const imgs = [...document.querySelectorAll('img, input[type="image"]')];
  return imgs.map((el, i) => {
    const rect = el.getBoundingClientRect();
    const visible = el.checkVisibility ? el.checkVisibility({visibilityProperty: true}) : (rect.width > 0 && rect.height > 0);
    let context = "";
    const figure = el.closest('figure');
    if (figure) {
      const caption = figure.querySelector('figcaption');
      if (caption) context = caption.textContent.trim();
    }
    if (!context) {
      const parent = el.parentElement;
      if (parent && parent.tagName !== 'BODY') {
        context = parent.textContent.trim().slice(0, 200);
      }
    }
    let selector = el.id ? `#${el.id}` : `img:nth-of-type(${i + 1})`;
    return {
      selector,
      src: el.src || el.getAttribute('src') || '',
      alt: el.getAttribute('alt') || '',
      has_alt: el.hasAttribute('alt'),
      width: Math.round(rect.width),
      height: Math.round(rect.height),
      visible: Boolean(visible && rect.width > 1 && rect.height > 1),
      context,
    };
  });
}"""


def extract_page_images(
    page: Page,
    max_images: int = MAX_PAGE_IMAGES,
    max_bytes: int = MAX_IMAGE_BYTES,
) -> list[PageImage]:
    """Extract visible images from page up to max_images, capturing their rendered image data."""
    raw_images = page.evaluate(EXTRACT_JS)
    results = []

    for item in raw_images:
        if len(results) >= max_images:
            break
        if not item["visible"]:
            continue

        selector = item["selector"]
        try:
            loc = page.locator(selector).first
            screenshot_bytes = loc.screenshot(type="png", timeout=2000)
            if len(screenshot_bytes) > max_bytes:
                continue

            results.append(
                PageImage(
                    selector=selector,
                    src=item["src"],
                    alt=item["alt"],
                    has_alt=item["has_alt"],
                    context=item["context"],
                    mime_type="image/png",
                    bytes_data=screenshot_bytes,
                    width=item["width"],
                    height=item["height"],
                )
            )
        except PlaywrightError:  # element detached, off-screen or timed out: skip this image only
            continue

    return results
