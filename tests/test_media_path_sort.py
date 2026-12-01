import pytest

from tdlib_media_uploader.core.sorting import media_path_sort


@pytest.mark.parametrize("mode", ["name", "mtime"])
def test_sort_unicode_digit_directories(tmp_path, mode):
    superscript = tmp_path / "²" / "photo.jpg"
    two = tmp_path / "２" / "photo.jpg"
    ten = tmp_path / "１０" / "photo.jpg"

    result = media_path_sort([ten, two, superscript], tmp_path, mode=mode, mtime_key=lambda _: 0)

    assert result == [superscript, two, ten]
