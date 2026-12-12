#!/bin/bash
set -Eeuo pipefail

version=9.0.2
url="https://ffmpeg.org/releases/ffmpeg-$version.tar.xz"
digest=8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e
flags=(--disable-autodetect --disable-debug --disable-doc --disable-ffplay --disable-gpl
       --disable-nonfree --enable-version3 --enable-static --disable-shared)
stage="$PWD/tools/ffmpeg"
mkdir -p "$stage"

verify_tools() {
    local tool info
    grep -q 'GNU LESSER GENERAL PUBLIC LICENSE' "$stage/LICENSE.txt" || return 1
    grep -q "$digest" "$stage/BUILD_INFO.txt" || return 1
    for tool in ffmpeg ffprobe; do
        file -b "$stage/$tool" | grep -q 'ELF 64-bit.*x86-64' || return 1
        info="$("$stage/$tool" -version)" || return 1
        [[ "$info" == "$tool version $version "* && "$info" == *"${flags[*]}"* &&
           "$info" != *"--enable-gpl"* && "$info" != *"--enable-nonfree"* ]] || return 1
    done
}

if [[ -f "$stage/LICENSE.txt" ]] && verify_tools; then exit 0; fi
work=$(mktemp -d)
cd "$work"
curl --fail --location --retry 3 "$url" -o source.tar.xz
echo "$digest  source.tar.xz" | sha256sum -c -
tar -xJf source.tar.xz
cd "ffmpeg-$version"
./configure "${flags[@]}"
make -j"$(nproc)" ffmpeg ffprobe > "$work/build.log" || { tail -100 "$work/build.log"; exit 1; }
install -m755 ffmpeg ffprobe "$stage/"
install -m644 COPYING.LGPLv3 "$stage/LICENSE.txt"
cat > "$stage/BUILD_INFO.txt" <<EOF
FFmpeg version: $version
Source archive: $url
Source archive SHA-256: $digest
Target architecture: Debian amd64
Configure: ${flags[*]}
License file: COPYING.LGPLv3 from the source archive
EOF
verify_tools
