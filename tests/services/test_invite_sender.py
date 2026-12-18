"""The label an email invite carries for its sender (TC-021): the name, else the neutral "Player 1a2b" the boards use."""
import uuid

import pytest

from app.db.models import User
from app.services.leaderboard_service import display_name

ID = uuid.UUID("1a2b3c4d-0000-4000-8000-000000000001")


@pytest.mark.parametrize("name", [None, "", "   ", "\t\n"])
def test_a_missing_or_blank_name_gets_the_neutral_label(name):
    assert display_name(User(id=ID, email="secret.person@example.com", name=name)) == "Player 1a2b"


def test_the_name_is_used_trimmed_and_the_label_never_holds_any_part_of_the_email():
    assert display_name(User(id=ID, email="secret.person@example.com", name="  Asha K  ")) == "Asha K"
    label = display_name(User(id=ID, email="secret.person@example.com", name=None))
    assert "secret" not in label and "example" not in label and "@" not in label
