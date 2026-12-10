"""화면 캡처에서 QR을 찾아 잘라내고, 화면 글자에서 숫자·남은 시간을 뽑는다.

oswarld/muse-korea (Apache-2.0)의 qr.py를 그대로 가져왔다.
"""
from __future__ import annotations

import io
import re

TIMER = re.compile(r"\d{1,2}\s*:\s*\d{2}|\d+\s*분|\d+\s*초")
HINTS = ("QR", "숫자", "남은", "스캔", "촬영", "인증")


MIN_SIDE = 100  # 이보다 작은 QR은 안내 그림 속 장식이다 (정부24 사용법 그림 등)


def find_qr(png: bytes):
    """캡처에서 가장 큰 QR 코드의 (내용, (left, top, right, bottom)) 를 돌려준다. 없으면 None."""
    import zxingcpp
    from PIL import Image

    image = Image.open(io.BytesIO(png)).convert("RGB")
    best = None
    for code in zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode):
        pos = code.position
        xs = [pos.top_left.x, pos.top_right.x, pos.bottom_right.x, pos.bottom_left.x]
        ys = [pos.top_left.y, pos.top_right.y, pos.bottom_right.y, pos.bottom_left.y]
        box = (min(xs), min(ys), max(xs), max(ys))
        area = (box[2] - box[0]) * (box[3] - box[1])
        if min(box[2] - box[0], box[3] - box[1]) < MIN_SIDE:
            continue
        if code.text and (best is None or area > best[2]):
            best = (code.text, box, area)
    return (best[0], best[1]) if best else None


def crop_qr(png: bytes, box, min_size: int = 480) -> bytes:
    """QR 주변 여백을 포함해 잘라내고, 휴대폰으로 찍기 쉽게 키운다."""
    from PIL import Image

    image = Image.open(io.BytesIO(png)).convert("RGB")
    left, top, right, bottom = box
    pad = max(8, int(max(right - left, bottom - top) * 0.14))
    region = image.crop((max(0, left - pad), max(0, top - pad), min(image.width, right + pad), min(image.height, bottom + pad)))
    scale = max(1, -(-min_size // max(region.width, 1)))
    if scale > 1:
        region = region.resize((region.width * scale, region.height * scale), Image.NEAREST)
    out = io.BytesIO()
    region.save(out, format="PNG")
    return out.getvalue()


def ascii_qr(text: str) -> str:
    """터미널에 바로 찍을 수 있는 QR."""
    import qrcode

    code = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_L)
    code.add_data(text)
    code.make(fit=True)
    buf = io.StringIO()
    code.print_ascii(out=buf, invert=True)
    return buf.getvalue().rstrip("\n")


def signature(text: str) -> str:
    """카운트다운을 뺀 화면 글자. 이 값이 바뀌면 화면이 실제로 바뀐 것이다."""
    return re.sub(r"\s+", " ", TIMER.sub("", text or "")).strip()


def focus(text: str, limit: int = 14) -> list[str]:
    """머리글·메뉴를 건너뛰고 QR 안내가 시작되는 부분의 줄만 추린다."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    start = next((i for i, ln in enumerate(lines) if any(h in ln for h in HINTS)), 0)
    return lines[max(0, start - 1): start + limit]


def numbers(lines: list[str]) -> list[str]:
    """화면에 단독으로 표시된 1~3자리 숫자 (앱에서 고르는 확인 숫자)."""
    found = [ln for ln in lines if re.fullmatch(r"\d{1,3}", ln)]
    if len(found) >= 2 and [int(n) for n in found] == list(range(1, len(found) + 1)):
        return []  # 01, 02, 03 … 은 안내 단계 번호다
    return found


def remaining(lines: list[str]) -> str:
    for ln in lines:
        match = re.search(r"\d{1,2}\s*:\s*\d{2}", ln)
        if match:
            return match.group(0).replace(" ", "")
    for ln in lines:
        match = re.search(r"(\d{1,3})\s*초\s*남", ln)  # "53초 남음"
        if match:
            return "%02d:%02d" % divmod(int(match.group(1)), 60)
    return ""
