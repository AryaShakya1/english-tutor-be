"""The product is called Cluelly: no user-facing "Daily Word" is left in the backend (TC-069, TC-070, TC-074)."""
import re
from pathlib import Path

from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
FILES = [*ROOT.joinpath("app").rglob("*.py"), *ROOT.joinpath("scripts").rglob("*.py"), *ROOT.joinpath("tests").rglob("*.py"),
         ROOT / "README.md", ROOT / "pyproject.toml", ROOT / ".env.example"]


def test_no_daily_word_brand_text_is_left():  # TC-069
    # The brand name only: the lower-case game concept "the daily word" is a feature, not the product name.
    found = [str(f.relative_to(ROOT)) for f in FILES if f.name != "test_branding.py" and "Daily Word" in f.read_text(encoding="utf-8")]
    assert found == []


def test_the_api_is_titled_cluelly():  # TC-070
    assert create_app().title == "Cluelly API"


def test_env_example_holds_only_placeholders_for_the_mail_settings():  # TC-074
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    key = re.search(r"^RESEND_API_KEY=(.*)$", text, re.M)
    sender = re.search(r"^MAIL_FROM=(.*)$", text, re.M)
    assert key is not None and key.group(1).strip() == ""
    assert sender is not None and sender.group(1).strip() in ("", "Cluelly <invites@your-domain.com>")
    assert "re_" not in text
