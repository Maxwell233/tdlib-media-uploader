"""Offline release metadata and per-platform artifact checks."""

import argparse
import hashlib
from pathlib import Path
import re


def verify(root, tag=None, assets=None):
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", version) or tag and tag != f"v{version}":
        raise ValueError("VERSION 与发布标签不一致")
    notes = (root / "RELEASE_NOTES.md").read_text(encoding="utf-8").strip().splitlines()
    history = (root / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    if len(notes) < 2 or notes[0] != f"# TDLib Media Uploader {version}" or f"## {version}" not in history:
        raise ValueError("发布说明或更新记录缺少对应版本")
    if assets is None:
        return
    names = {f"TDLib.Media.Uploader-v{version}-{suffix}" for suffix in ("windows-x64.zip", "macos-arm64.dmg", "linux-amd64.deb")}
    if {p.name for p in assets.iterdir()} != names | {name + ".sha256" for name in names}:
        raise ValueError("需要当前版本的 Windows ZIP、macOS DMG、Debian DEB 和三份校验文件")
    checksums = []
    for name in sorted(names):
        with (assets / name).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        supplied = (assets / (name + ".sha256")).read_text(encoding="utf-8").split()
        if supplied != [digest, name]:
            raise ValueError(f"{name} 校验失败")
        checksums.append(f"{digest}  {name}\n")
    (assets / "SHA256SUMS").write_text("".join(checksums), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag")
    parser.add_argument("--assets", type=Path)
    args = parser.parse_args()
    verify(Path(__file__).resolve().parents[1], args.tag, args.assets)
