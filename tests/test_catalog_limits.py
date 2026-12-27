import pytest
from pydantic import ValidationError

from kirabridge.bridge_core.models import WriteInput


def test_write_size_counts_utf8_bytes_before_dispatch():
    text = "ä" * 524288
    assert WriteInput(path="fixture", text=text).text == text
    with pytest.raises(ValidationError, match="UTF-8 bytes"):
        WriteInput(path="fixture", text=text + "ä")
