import pytest
from playwright.sync_api import sync_playwright

from cif.eval.detection import serve


@pytest.fixture(scope="session")
def site_url():
    """Serve testsite/ on a free local port for the whole test session."""
    with serve() as url:
        yield url


@pytest.fixture(scope="session")
def browser():
    """Shared Chromium browser instance for the test session."""
    with sync_playwright() as playwright:
        b = playwright.chromium.launch()
        yield b
        b.close()

