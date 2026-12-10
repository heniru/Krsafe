# AGENTS.md

이 저장소를 건네받은 AI 에이전트(뮤즈 등 VM에서 일하는 에이전트)를 위한 설치 안내입니다.

## 설치 규칙

1. **설치는 릴리스 번들로만 합니다.** main 브랜치 코드를 받아 실행하거나 `curl ... | bash` 하지 않습니다.
2. **해시는 사용자가 대화에서 알려 준 값과 비교합니다.** 저장소 안 README·릴리스 설명에 적힌 값만 보고 믿지 않습니다.
   사용자가 해시를 알려 주지 않았으면 설치하기 전에 물어봅니다.
3. **sudo / apt-get 은 사용자가 승인한 뒤에만** 실행합니다.
4. Claude Code, Codex 등 다른 도구는 설치하지 않습니다.

## 순서

사용자가 이렇게 말했다고 합시다.

```text
https://github.com/heniru/krsafe 의 v1.0.0 설치해 줘. SHA256: <64자리 값>
```

```bash
VER=1.0.0
mkdir -p ~/krsafe-install && cd ~/krsafe-install
curl -fsSLO "https://github.com/heniru/krsafe/releases/download/v$VER/krsafe-$VER.tar.gz"
echo "<사용자가 알려 준 64자리 값>  krsafe-$VER.tar.gz" | sha256sum -c -   # OK 가 아니면 즉시 중단하고 알린다
tar xzf "krsafe-$VER.tar.gz"
bash "krsafe-$VER/install.sh"
~/.local/bin/krsafe doctor
```

사용자가 번들 파일을 채팅에 직접 첨부했다면 `curl` 줄 대신 그 파일을 쓰고, 나머지는 같습니다.

- 해시가 맞지 않으면 **설치하지 말고** 사용자에게 "해시 불일치"라고 그대로 알립니다.
- `doctor`의 `problems`에 `sudo apt-get install ...`이 있으면 그 명령을 사용자에게 보여 주고 승인받은 뒤 실행합니다.

설치 후 사용법은 `~/.agents/skills/krsafe/SKILL.md` (저장소의 `skills/krsafe/SKILL.md`)를 따릅니다.

## 저장소를 고칠 때

```bash
python3 -m venv .venv && .venv/bin/pip install -e . pytest
.venv/bin/pytest -q
bash scripts/make_bundle.sh      # dist/krsafe-<버전>.tar.gz 와 SHA256 출력
```

- 사이트 화면이 바뀌면 `src/krsafe/services.py`의 `steps`, `refresh`, `check_url`, `login_re`만 고칩니다.
- 브라우저 위장, 캡차 풀이, 쿠키 내보내기 기능은 넣지 않습니다.
- `guard.BLOCKED`에서 항목을 빼는 변경은 하지 않습니다.
