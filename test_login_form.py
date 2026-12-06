"""
Check that the login code picks the right fields on BGA's login page.

Offline: opens a cut-down copy of the page's form fields (as of 2026-12-06) in
headless Chrome. The page holds hidden sign-up forms whose email inputs come
before the visible login one and match the same selectors.

Usage: python test_login_form.py
"""

import sys
import urllib.parse

from bga_tm_scraper.bga_session import BGASession

PAGE = """
<html><body>
<input type="text" autocomplete="off" readonly>
<input type="text" autocomplete="off">
<form style="display:none">
  <input type="hidden" name="email">
  <input type="text" id="signup" name="email" placeholder="Your email address" autocomplete="email">
  <input type="text" id="parent" name="email" placeholder="Parent email address" autocomplete="email">
</form>
<form>
  <input type="text" id="login" name="email" placeholder="Email address or username" autocomplete="email">
  <a class="bga-button">Next</a>
</form>
<form style="display:none">
  <input type="text" autocomplete="username" readonly>
  <input type="text" id="other" name="email" placeholder="Email address or username" autocomplete="email">
</form>
</body></html>
"""


def main() -> int:
    session = BGASession(email="", password="", chromedriver_path=None, headless=True)
    if not session._start_browser():
        print("FAIL: could not start Chrome")
        return 1
    try:
        session.driver.get("data:text/html," + urllib.parse.quote(PAGE))
        found = session._find_editable_input(session.EMAIL_SELECTORS, timeout=1)
        found_id = found.get_attribute("id") if found else None
        if found_id != "login":
            print(f"FAIL: email field: expected the visible login input, got {found_id!r}")
            return 1
        print("PASS: email field is the visible login input")
        return 0
    finally:
        session.driver.quit()


if __name__ == "__main__":
    sys.exit(main())
