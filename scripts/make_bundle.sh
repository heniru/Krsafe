#!/usr/bin/env bash
# 릴리스 번들 만들기: dist/krsafe-<버전>.tar.gz
# 안에 휠, requirements.lock(해시 고정), install.sh, SHA256SUMS 가 들어간다.
set -euo pipefail
cd "$(dirname "$0")/.."

VER="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/krsafe/__init__.py)"
NAME="krsafe-$VER"
rm -rf dist build
mkdir -p "dist/$NAME"

python3 -m pip wheel --quiet --no-deps --wheel-dir "dist/$NAME" .
cp install.sh requirements.lock README.md LICENSE NOTICE.md "dist/$NAME/"
(cd "dist/$NAME" && sha256sum krsafe-*.whl requirements.lock install.sh > SHA256SUMS)

# 같은 내용이면 같은 해시가 나오도록 시간·소유자를 고정한다
tar --sort=name --mtime='2026-01-01 00:00Z' --owner=0 --group=0 --numeric-owner \
  -C dist -cf - "$NAME" | gzip -n > "dist/$NAME.tar.gz"

echo "번들: dist/$NAME.tar.gz"
echo "SHA256: $(sha256sum "dist/$NAME.tar.gz" | cut -d' ' -f1)"
