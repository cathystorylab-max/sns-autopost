"""Pinterest API v5 핀 게시 (Standard 승인 후 사용).

필요 값: PINTEREST_APP_ID, PINTEREST_APP_SECRET, PINTEREST_REFRESH_TOKEN, PINTEREST_BOARD_ID
"""
import base64
import os

import requests

API = "https://api.pinterest.com/v5"


def configured() -> bool:
    return all(os.environ.get(k) for k in (
        "PINTEREST_APP_ID", "PINTEREST_APP_SECRET", "PINTEREST_REFRESH_TOKEN", "PINTEREST_BOARD_ID"))


def access_token() -> str:
    r = requests.post(
        f"{API}/oauth/token",
        auth=(os.environ["PINTEREST_APP_ID"], os.environ["PINTEREST_APP_SECRET"]),
        data={"grant_type": "refresh_token", "refresh_token": os.environ["PINTEREST_REFRESH_TOKEN"]},
        timeout=30,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"Pinterest 토큰 갱신 실패 {r.status_code} {r.text[:300]}")
    return r.json()["access_token"]


def _ctype(name: str) -> str:
    n = name.lower()
    return "image/png" if n.endswith(".png") else "image/webp" if n.endswith(".webp") else "image/jpeg"


def post(images: list[tuple[str, bytes]], caption: str) -> str:
    """images: [(파일명, 바이트)] — 이미지 전용(1장=단일, 2~5장=캐러셀)."""
    lines = [l for l in caption.splitlines() if l.strip()]
    title = (lines[0] if lines else "")[:100]
    description = caption[:500]
    if len(images) == 1:
        name, data = images[0]
        media = {"source_type": "image_base64", "content_type": _ctype(name),
                 "data": base64.b64encode(data).decode()}
    else:
        media = {"source_type": "multiple_image_base64", "items": [
            {"content_type": _ctype(n), "data": base64.b64encode(d).decode()} for n, d in images[:5]]}
    body = {"board_id": os.environ["PINTEREST_BOARD_ID"], "title": title,
            "description": description, "media_source": media}
    r = requests.post(f"{API}/pins", json=body, timeout=120,
                      headers={"Authorization": f"Bearer {access_token()}"})
    if r.status_code >= 400:
        raise RuntimeError(f"Pinterest 게시 실패 {r.status_code} {r.text[:300]}")
    return r.json()["id"]
