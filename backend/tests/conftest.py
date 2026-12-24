import pytest
from playwright.sync_api import sync_playwright

from cif.eval.detection import serve


@pytest.fixture(scope="session")
def site_url():
    """Serve testsite/ on a free local port for the whole test session."""
    with serve() as url:
        yield url


@pytest.fixture(scope="module")
def browser():
    """Chromium for one test module. Module scope, not session: a Playwright instance left open
    across modules breaks every later test that starts its own (sync API inside a running loop)."""
    with sync_playwright() as playwright:
        b = playwright.chromium.launch()
        yield b
        b.close()

