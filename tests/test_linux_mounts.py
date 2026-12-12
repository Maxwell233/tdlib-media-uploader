from unittest.mock import mock_open, patch

from tdlib_media_uploader.core import filesystem


def test_linux_mounts_override_path_hints_and_use_most_specific_match(monkeypatch):
    monkeypatch.setattr(filesystem.sys, "platform", "linux")
    monkeypatch.setattr(filesystem, "_LINUX_MOUNT_CACHE", None)
    mounts = r"""24 1 8:1 / / rw - ext4 /dev/root rw
25 24 0:6 / /srv/shared\040media rw shared:1 - cifs //example/media rw
26 25 8:2 / /srv/shared\040media/local rw - ext4 /dev/local rw
27 24 8:3 / /mnt/disk rw - btrfs /dev/disk rw
28 24 0:7 / /home/user/nas rw - nfs4 host:/files rw
malformed
"""
    with patch.object(filesystem, "open", mock_open(read_data=mounts), create=True) as reader:
        assert filesystem.is_network_path("/srv/shared media/a.mp4")
        assert not filesystem.is_network_path("/srv/shared media/local/a.mp4")
        assert not filesystem.is_network_path("/srv/shared media2/a.mp4")
        assert not filesystem.is_network_path("/mnt/disk/a.mp4")
        assert filesystem.is_network_path("/home/user/nas")
        reader.assert_called_once()


def test_linux_mounts_unavailable_keep_prefix_fallback(monkeypatch):
    monkeypatch.setattr(filesystem.sys, "platform", "linux")
    monkeypatch.setattr(filesystem, "_LINUX_MOUNT_CACHE", None)
    with patch.object(filesystem, "open", side_effect=OSError, create=True):
        assert filesystem.is_network_path("/mnt/media")
        assert not filesystem.is_network_path("/home/user/media")
