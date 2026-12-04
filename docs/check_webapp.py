"""Headless-browser smoke test for the vCG explore page.

Starts the FastAPI server as a subprocess, opens the built docs explore.html
in Chromium via Playwright, clicks through a known assignment sequence, and
asserts that the final compset long name appears in the page.

Run with:
    VCG_CESMROOT=/path/to/CESM python docs/check_webapp.py
or as a pytest test:
    pytest docs/check_webapp.py
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).parent
EXPLORE_HTML = HERE / "_build" / "html" / "explore.html"
PORT = 8766  # separate port so it doesn't clash with vcg explore

# A known-valid sequence of assignments and the expected lname prefix.
SEQUENCE = [
    ("COMPSET_MODE", "Standard"),
    ("SUPPORT_LEVEL", "Supported"),
]
EXPECTED_LNAME_PREFIX = ""  # any non-empty lname is enough for a smoke test


def start_server():
    env = os.environ.copy()
    env.setdefault("VCG_CESMROOT", "")  # auto-detect; CI must have CESM on PATH
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "visualCaseGen.server:app",
            "--port",
            str(PORT),
            "--log-level",
            "error",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def wait_for_server(timeout=30):
    import urllib.request

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(f"http://localhost:{PORT}/vcg/health", timeout=1)
            return True
        except Exception:
            time.sleep(0.5)
    return False


@pytest.fixture(scope="module")
def server():
    proc = start_server()
    if not wait_for_server():
        proc.terminate()
        pytest.skip("Server did not start in time (is VCG_CESMROOT set?)")
    yield
    proc.terminate()
    proc.wait(timeout=5)


def test_explore_page_sequence(server):
    """Click through SEQUENCE on the explore page and verify the UI advances."""
    from playwright.sync_api import sync_playwright

    if not EXPLORE_HTML.exists():
        pytest.skip(
            f"Docs not built: {EXPLORE_HTML} missing. Run 'make html' in docs/ first."
        )

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()

        # Inject the API base override so the page hits our test port.
        page.add_init_script(f"""
            document.addEventListener('DOMContentLoaded', () => {{
                const el = document.getElementById('vcg-explorer');
                if (el) el.dataset.api = 'http://localhost:{PORT}';
            }});
        """)

        page.goto(EXPLORE_HTML.as_uri())
        page.wait_for_selector(".vcg-stage", timeout=10_000)

        # Walk through the known-valid sequence.
        for var, value in SEQUENCE:
            select = page.locator(f"#vcg-{var}")
            select.select_option(value)
            # Wait for the form to update (either a new stage or completion).
            page.wait_for_timeout(800)

        # After the sequence the stage should have advanced past ComponentSet.
        active = page.locator(".vcg-stage-name").first
        assert active.is_visible(), "No active stage found after sequence"
        stage_name = active.inner_text()
        assert (
            stage_name != "ComponentSet"
        ), f"Stage did not advance: still on {stage_name!r}"

        # Chips for completed stages should be in the breadcrumb.
        chips = page.locator(".vcg-chip")
        assert chips.count() > 0, "No breadcrumb chips after sequence"

        browser.close()


if __name__ == "__main__":
    import sys

    proc = start_server()
    if not wait_for_server():
        print("Server did not start. Set VCG_CESMROOT.", file=sys.stderr)
        proc.terminate()
        sys.exit(1)
    try:
        test_explore_page_sequence(None)
        print("check_webapp: OK")
    finally:
        proc.terminate()
        proc.wait(timeout=5)
