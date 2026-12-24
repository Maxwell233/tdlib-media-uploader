#!/bin/bash
# Run only in a clean python:3.13-slim-bookworm build container.
set -Eeuo pipefail
test "$(dpkg --print-architecture)" = amd64
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
# Use the same Qt runtime dependencies for tests as for the installed package.
mapfile -t libs < <(sed -n '/^Depends:/,/^Recommends:/p' packaging/debian/control |
    sed -E 's/^Recommends:.*//; s/^Depends: //; s/ \([^)]*\)//g' | tr ', ' '\n' | sed '/^$/d')
apt-get install -y --no-install-recommends build-essential pkg-config nasm xz-utils \
    curl ca-certificates file xvfb xauth fonts-noto-cjk fonts-noto-core "${libs[@]}"
python -m pip install --no-binary imageio-ffmpeg -r requirements-build-lock.txt -r requirements-test.txt
python -m pip check
bash packaging/debian/ffmpeg.sh

export PATH="$PWD/tools/ffmpeg:$PATH" PYTHONPATH="$PWD/src" QT_QPA_PLATFORM=offscreen
python -m compileall -q src tests
python -m pytest -q tests
python -c 'from tdlib_media_uploader.app import run_self_test; raise SystemExit(run_self_test())'
for scale in 1 1.25 1.5 2; do
    TDLIB_UI_CAPTURE_DIR="$PWD/build/ui-previews/$scale" QT_QPA_PLATFORM=xcb QT_SCALE_FACTOR="$scale" TDLIB_UI_EXPECTED_DPR="$scale" \
        xvfb-run -a -s '-screen 0 2560x1600x24 -dpi 96' python -m pytest -q \
        tests/test_ui_refresh_regressions.py tests/test_telegram_targets.py tests/test_delivery_guards.py \
        -k 'rendered_theme_at_minimum_size or overview_cards_keyboard_focus or test_draft or test_clear_concurrency or topic_actions_fit_narrow or recent_target_preview or test_queue_pause'
done
python -m PyInstaller --noconfirm --clean tdlib_media_uploader.spec

app="dist/TDLib Media Uploader"
for item in LICENSE ATTRIBUTION THIRD_PARTY_LICENSES.md tools/ffmpeg/{LICENSE,BUILD_INFO}.txt; do
    test -s "$app/_internal/$item"
done
test -z "$(find "$app" \( -name 'pytest*' -o -name '_pytest' -o -name config.toml \
    -o -name td.binlog -o -name 'ffmpeg-linux-*' -o -name test_audit_regressions.py \) -print -quit)"

version=$(cat VERSION)
package=tdlib-media-uploader
root=$(mktemp -d)
chmod 755 "$root"
install -d "$root/DEBIAN" "$root/opt" "$root/usr/bin"
sed "s/@VERSION@/$version/" packaging/debian/control > "$root/DEBIAN/control"
cp -a "$app" "$root/opt/$package"
cat > "$root/usr/bin/$package" <<'EOF'
#!/bin/sh
exec "/opt/tdlib-media-uploader/TDLib Media Uploader" "$@"
EOF
chmod 755 "$root/usr/bin/$package"
install -Dm644 packaging/debian/$package.desktop "$root/usr/share/applications/$package.desktop"
install -Dm644 assets/tdlib_media_uploader_icon.png "$root/usr/share/pixmaps/$package.png"
install -Dm644 LICENSE "$root/usr/share/doc/$package/copyright"
install -m644 README.md README.zh-CN.md CHANGELOG.md "$root/usr/share/doc/$package/"
deb="TDLib.Media.Uploader-v$version-linux-amd64.deb"
dpkg-deb --build --root-owner-group -Zzstd -z5 "$root" "dist/$deb"
(cd dist && sha256sum "$deb" > "$deb.sha256")
