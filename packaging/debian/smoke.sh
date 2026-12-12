#!/bin/bash
# Run in a fresh Debian slim container with the dist directory mounted read-only.
set -Eeuo pipefail
export DEBIAN_FRONTEND=noninteractive
cd /dist
sha256sum -c ./*-linux-amd64.deb.sha256
test "$(dpkg-deb -f ./*-linux-amd64.deb Architecture)" = amd64
apt-get update -qq
apt-get install -y --no-install-recommends ./*-linux-amd64.deb \
    desktop-file-utils xvfb xauth xdotool fonts-noto-cjk
desktop-file-validate /usr/share/applications/tdlib-media-uploader.desktop
test -s /usr/share/pixmaps/tdlib-media-uploader.png
useradd -m tester
cd /tmp
runuser -u tester -- tdlib-media-uploader --self-test
test -d /home/tester/.local/share/tdlib-media-uploader/data/telegram/database
export XDG_DATA_HOME="/home/tester/user data"
data="$XDG_DATA_HOME/tdlib-media-uploader/data"
runuser -u tester -- xvfb-run -a -s '-screen 0 1920x1080x24' bash -ec '
    tdlib-media-uploader &
    pid=$!
    trap "kill $pid 2>/dev/null || true" EXIT
    timeout 30 xdotool search --sync --onlyvisible --name "^TDLib Media Uploader .*V[0-9]"
    kill -0 "$pid"
'
test -s "$data/config.toml"
test "$(stat -c '%U:%a' "$data")" = tester:700
sha256sum "$data/config.toml" > /tmp/config.sha256
apt-get purge -y tdlib-media-uploader
test ! -e /opt/tdlib-media-uploader
test ! -e /usr/bin/tdlib-media-uploader
sha256sum -c /tmp/config.sha256
