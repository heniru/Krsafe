# 출처와 라이선스

krsafe
Copyright 2026 heniru

이 저장소의 코드와 문서는 Apache License 2.0을 따릅니다 ([LICENSE](LICENSE)).

## 가져온 코드

[oswarld/muse-korea](https://github.com/oswarld/muse-korea) (Apache-2.0, Copyright 2026 oswarld)에서
아래 부분을 가져와 고쳤습니다.

| 파일 | 가져온 것 | 바꾼 점 |
| --- | --- | --- |
| `src/krsafe/services.py` | 서비스별 로그인 주소·버튼 글자·확인 주소 | 민감 서비스(정부24) 기본 끔, `--url`은 https만 허용 |
| `src/krsafe/qr.py` | 화면 캡처에서 QR 찾기·숫자·남은 시간 읽기 | 그대로 |
| `src/krsafe/flow.py` | QR 로그인 대기·만료 시 재발급·팝업 따라가기 흐름 | 쿠키를 직접 읽지 않고 게이트에 맡김, 끝나면 QR 이미지 삭제, 쿠키 내보내기·가져오기 삭제 |

새로 만든 부분: 게이트(`daemon.py`, `guard.py`, `session.py`), 감사 기록, 해시 고정 설치(`install.sh`, `requirements.lock`).

## 쓰는 라이브러리 (설치할 때 PyPI에서 해시를 확인하며 받음)

| 라이브러리 | 라이선스 | 용도 |
| --- | --- | --- |
| Playwright for Python | Apache-2.0 | 브라우저 조작 |
| websockets | BSD-3-Clause | 게이트 |
| Pillow | MIT-CMU | 화면 캡처 자르기 |
| zxing-cpp | Apache-2.0 | QR 인식 |
| qrcode | BSD | 터미널에 QR 그리기 |

## 상표와 약관

krsafe는 개인이 지인과 쓰려고 만든 비공식 도구입니다. 네이버, 카카오, 쿠팡, 정부24, 코레일, 캐치테이블,
당근, 뮤즈 어느 곳과도 관계가 없습니다. 각 서비스는 자동화된 접근을 약관으로 제한할 수 있으며,
사용에 따른 책임은 사용자에게 있습니다. 소프트웨어는 보증 없이 제공됩니다.
