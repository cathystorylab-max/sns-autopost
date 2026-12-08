"""X (Twitter) API v2 게시 — OAuth 1.0a 사용자 토큰 (종량제 크레딧 필요).

필요 값: X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_SECRET
사진 최대 4장 또는 영상 1개. 본문은 280(가중치) 이내로 자름 (한글 1자 = 2).
"""
import os
import time
import unicodedata

import requests
from requests_oauthlib import OAuth1

API = "https://api.x.com/2"
VIDEO_EXT = (".mp4", ".mov")


def configured() -> bool:
    return all(os.environ.get(k) for k in ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET"))


def _auth():
    return OAuth1(os.environ["X_API_KEY"], os.environ["X_API_SECRET"],
                  os.environ["X_ACCESS_TOKEN"], os.environ["X_ACCESS_SECRET"])


def _check(r):
    if r.status_code >= 400:
        raise RuntimeError(f"X API {r.request.method} {r.url} -> {r.status_code} {r.text[:300]}")
    return r.json() if r.content else {}


def _weight(ch: str) -> int:
    # X 가중치: 라틴/기본 문자 1, 한중일 등 넓은 문자 2
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def fit_text(text: str, limit: int = 280) -> str:
    total, out = 0, []
    for ch in text:
        w = _weight(ch)
        if total + w > limit:
            break
        out.append(ch)
        total += w
    return "".join(out).rstrip()


def _mime(name: str) -> str:
    n = name.lower()
    if n.endswith(".png"):
        return "image/png"
    if n.endswith(".webp"):
        return "image/webp"
    if n.endswith(".gif"):
        return "image/gif"
    if n.endswith(VIDEO_EXT):
        return "video/mp4"
    return "image/jpeg"


def _upload_image(name: str, data: bytes) -> str:
    r = requests.post(f"{API}/media/upload", auth=_auth(), timeout=120,
                      files={"media": (name, data, _mime(name))},
                      data={"media_category": "tweet_image"})
    return _check(r)["data"]["id"]


def _upload_video(name: str, data: bytes) -> str:
    init = _check(requests.post(f"{API}/media/upload/initialize", auth=_auth(), timeout=60, json={
        "media_type": "video/mp4", "total_bytes": len(data), "media_category": "tweet_video"}))
    mid = init["data"]["id"]
    chunk = 4 * 1024 * 1024
    for i in range(0, len(data), chunk):
        _check(requests.post(f"{API}/media/upload/{mid}/append", auth=_auth(), timeout=300,
                             files={"media": ("chunk", data[i:i + chunk], "application/octet-stream")},
                             data={"segment_index": str(i // chunk)}))
    info = _check(requests.post(f"{API}/media/upload/{mid}/finalize", auth=_auth(), timeout=60))
    state = (info.get("data", {}).get("processing_info") or {})
    start = time.time()
    while state.get("state") in ("pending", "in_progress"):
        if time.time() - start > 600:
            raise RuntimeError("X 영상 처리 시간 초과")
        time.sleep(state.get("check_after_secs", 5))
        st = _check(requests.get(f"{API}/media/upload", auth=_auth(), timeout=60,
                                 params={"command": "STATUS", "media_id": mid}))
        state = st.get("data", {}).get("processing_info") or {}
    if state.get("state") == "failed":
        raise RuntimeError(f"X 영상 처리 실패: {state}")
    return mid


def post(media: list[tuple[str, bytes]], text: str) -> str:
    """media: [(파일명, 바이트)] — 영상이 있으면 첫 영상 1개만, 아니면 사진 최대 4장."""
    videos = [m for m in media if m[0].lower().endswith(VIDEO_EXT)]
    if videos:
        ids = [_upload_video(*videos[0])]
    else:
        ids = [_upload_image(n, d) for n, d in media[:4]]
    body = {"text": fit_text(text)}
    if ids:
        body["media"] = {"media_ids": ids}
    r = requests.post(f"{API}/tweets", auth=_auth(), json=body, timeout=60)
    return _check(r)["data"]["id"]
