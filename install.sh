#!/usr/bin/env bash
# krsafe 설치 스크립트. 릴리스 번들(krsafe-<버전>.tar.gz)을 풀어 그 폴더 안에서 실행한다.
#
#   sha256sum krsafe-1.0.0.tar.gz      # 계정 주인이 알려 준 값과 같은지 먼저 확인
#   tar xzf krsafe-1.0.0.tar.gz && bash krsafe-1.0.0/install.sh
#
# 하는 일
#   - 전용 가상환경(~/.local/share/krsafe/venv)을 만든다. 시스템 Python은 건드리지 않는다.
#   - 의존 라이브러리를 requirements.lock 에 적힌 버전·해시와 정확히 같은 것만 설치한다 (--require-hashes).
#   - 번들 안의 krsafe 휠을 인터넷 없이 설치한다.
#   - ~/.local/bin/krsafe 링크를 만든다.
# 하지 않는 일
#   - main 브랜치에서 코드를 내려받아 실행하지 않는다 (curl | bash 없음).
#   - sudo / apt-get 을 실행하지 않는다. 필요한 시스템 패키지는 `krsafe doctor` 가 알려 준다.
#   - Claude Code, Codex 등 다른 도구를 설치하지 않는다.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${KRSAFE_PREFIX:-$HOME/.local/share/krsafe}"
BIN="${KRSAFE_BIN:-$HOME/.local/bin}"

say() { printf '%s\n' "$*"; }
fail() { say "설치 실패: $*" >&2; exit 1; }

[ -f "$HERE/requirements.lock" ] || fail "requirements.lock 이 없습니다. 릴리스 번들을 푼 폴더에서 실행하세요."
WHEEL="$(ls "$HERE"/krsafe-*-py3-none-any.whl 2>/dev/null | head -1)"
[ -n "$WHEEL" ] || fail "krsafe 휠 파일이 없습니다. 릴리스 번들을 푼 폴더에서 실행하세요."

# 번들 안 파일이 SHA256SUMS 와 맞는지 확인 (번들 전체 해시는 설치 전에 이미 확인했어야 한다)
if [ -f "$HERE/SHA256SUMS" ]; then
  if command -v sha256sum >/dev/null 2>&1; then
    (cd "$HERE" && sha256sum -c --quiet SHA256SUMS) || fail "번들 안 파일 해시가 맞지 않습니다"
  elif command -v shasum >/dev/null 2>&1; then
    (cd "$HERE" && shasum -a 256 -c --quiet SHA256SUMS) || fail "번들 안 파일 해시가 맞지 않습니다"
  fi
fi

PY=""
for cand in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$(command -v "$cand")"; break
  fi
done
[ -n "$PY" ] || fail "Python 3.10 이상이 필요합니다"
say "python: $("$PY" --version)"

if [ ! -x "$PREFIX/venv/bin/python" ]; then
  mkdir -p "$PREFIX"
  "$PY" -m venv "$PREFIX/venv" || fail "가상환경을 만들지 못했습니다 (데비안·우분투라면 python3-venv 패키지가 필요합니다)"
fi
VPY="$PREFIX/venv/bin/python"

say "의존 라이브러리 설치 중 (해시 검증)..."
"$VPY" -m pip install --quiet --disable-pip-version-check --require-hashes --only-binary=:all: \
  -r "$HERE/requirements.lock" || fail "의존 라이브러리 설치 (해시가 맞지 않거나 네트워크 문제)"
"$VPY" -m pip install --quiet --disable-pip-version-check --no-deps --no-index --force-reinstall "$WHEEL" \
  || fail "krsafe 설치"

mkdir -p "$BIN"
ln -sf "$PREFIX/venv/bin/krsafe" "$BIN/krsafe"
say "krsafe: $("$BIN/krsafe" --version) ($BIN/krsafe)"

"$BIN/krsafe" setup || fail "krsafe setup"

case ":$PATH:" in
  *":$BIN:"*) ;;
  *) say ""; say "참고: $BIN 이 PATH에 없습니다. 새 셸에서는 $BIN/krsafe 로 실행하세요." ;;
esac
say ""
say "설치 완료. 다음: krsafe doctor   (problems 가 [] 이면 준비 끝)"
