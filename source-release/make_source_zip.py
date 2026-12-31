import hashlib
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
out_dir = root / "source-release"
out = out_dir / "TDLib.Media.Uploader-v2.5.55-workbuddy-source.zip"
inner = "TDLib.Media.Uploader-v2.5.55-workbuddy-src"

dirs = ["src", "tests", "assets", "resources", "packaging", ".github"]
files = [
    "VERSION", "README.md", "CHANGELOG.md", "RELEASE_NOTES.md",
    "LICENSE", "ATTRIBUTION", "THIRD_PARTY_LICENSES.md",
    "requirements.txt", "requirements-lock.txt",
    "requirements-build.txt", "requirements-build-lock.txt",
    "requirements-test.txt", "tdlib_media_uploader.spec",
    "tools/README.txt", "tools/ffmpeg-windows.json", "tools/verify_release.py",
]
skip_parts = {"__pycache__", ".pytest_cache", ".git", ".venv", "data", "build", "dist"}
skip_suffix = (".pyc", ".pyo", ".exe", ".dll", ".so", ".dylib", ".db", ".log")

guide = """TDLib Media Uploader v2.5.55-workbuddy 源码包 - 给朋友的运行说明
================================================================

一、这个包里有什么
- src/          完整 Python 源码（GUI、TDLib 交互、上传/下载/转发、测试覆盖）
- tests/        单元测试与 GUI 回归测试（pytest）
- assets/       图标；resources/default_config.toml 为默认配置模板（不含真实账号）
- packaging/    Debian 打包脚本；.github/ 为 CI 配置
- tdlib_media_uploader.spec  PyInstaller 打包配置
- 本包不含：data/（登录态、缓存、个人配置）、API 凭据、ffmpeg 二进制、.git 历史、构建产物

二、只想用软件（推荐给普通朋友）
不需要源码。直接拿发布包：
  TDLib.Media.Uploader-v2.5.55-workbuddy-windows-x64.zip
解压到任意可写目录，运行「TDLib Media Uploader.exe」即可，首次启动在设置里
填写自己的 Telegram API ID / API Hash 并登录（https://my.telegram.org/）。

三、想自己改代码 / 运行源码
1. 需要 Python 3.13（64 位）。
2. 在解压后的目录执行：
     python -m venv .venv
     .venv/Scripts/python.exe -m pip install -r requirements-lock.txt
     .venv/Scripts/python.exe -m pip install -r requirements-test.txt
3. 运行源码（GUI）：
     set PYTHONPATH=src && .venv\\Scripts\\python.exe -m tdlib_media_uploader
   Git Bash 下可用：PYTHONPATH=src .venv/Scripts/python.exe -m tdlib_media_uploader
4. 自检 / 跑测试：
     PYTHONPATH=src .venv/Scripts/python.exe -c "from tdlib_media_uploader.core.self_test import run_self_test; print(run_self_test())"
     PYTHONPATH=src .venv/Scripts/python.exe -m pytest -q
5. 自行打包 exe：
     .venv/Scripts/python.exe -m pip install -r requirements-build-lock.txt
     .venv/Scripts/pyinstaller.exe --noconfirm tdlib_media_uploader.spec
   程序首次运行会自己创建 data/ 目录；视频日期读取依赖 tools/ffmpeg 或
   imageio-ffmpeg 自带的 ffmpeg，缺失不影响基本上传。

四、安全提醒
- 千万不要把 data/ 目录发给任何人：里面有 Telegram 登录数据库、缓存和你的
  data/config.toml（含 API ID / API Hash、代理密码、目标 Chat ID）。
- 本源码包内的 resources/default_config.toml 只是占位模板，没有真实凭据。
- 朋友需要自己申请 Telegram API ID / API Hash，用自己的账号登录。
"""

TEXT_EXT = (".py", ".toml", ".md", ".txt", ".json", ".sh", ".spec", ".cfg", ".desktop", ".yml", ".yaml", ".ini")
REDACTIONS = (
    ("MyEdging [Fansone]", "示例频道 [Demo]"),
    ("MyEdging", "示例频道"),
    ("Myke New", "示例群组"),
    ("3495638417", "1234567890"),
    ("4401238272", "1234567891"),
    ("62857", "12345"),
)


def sanitize(text: str) -> str:
    for old, new in REDACTIONS:
        text = text.replace(old, new)
    return text


def add_file(zf: zipfile.ZipFile, p: Path, arcname: str) -> None:
    if p.suffix.lower() in TEXT_EXT:
        raw = p.read_bytes()
        try:
            text = sanitize(raw.decode("utf-8"))
            zf.writestr(arcname, text.encode("utf-8"))
            return
        except UnicodeDecodeError:
            pass
    zf.write(p, arcname)


out_dir.mkdir(parents=True, exist_ok=True)
count = 0
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for d in dirs:
        for p in sorted((root / d).rglob("*")):
            if not p.is_file():
                continue
            parts = p.parts
            if any(x in skip_parts for x in parts) or p.name.endswith(skip_suffix):
                continue
            if "config.toml" in p.name and p.name != "default_config.toml":
                continue
            add_file(zf, p, f"{inner}/{p.relative_to(root).as_posix()}")
            count += 1
    for f in files:
        p = root / f
        if p.is_file():
            add_file(zf, p, f"{inner}/{f}")
            count += 1
    zf.writestr(f"{inner}/给朋友的运行说明.txt", guide.encode("utf-8"))
    count += 1

h = hashlib.sha256(out.read_bytes()).hexdigest()
(out.with_suffix(out.suffix + ".sha256")).write_text(h + "  " + out.name + "\n", encoding="utf-8")

with zipfile.ZipFile(out) as zf:
    names = zf.namelist()
    bad = [
        n for n in names
        if "/data/" in n
        or ("config.toml" in n and "default_config" not in n)
        or n.endswith((".exe", ".dll", ".db"))
    ]
    print("files", count, "size", out.stat().st_size, "sha256", h)
    print("sensitive_hits", bad)
    print("top_level", sorted({n.split("/")[1] for n in names}))
