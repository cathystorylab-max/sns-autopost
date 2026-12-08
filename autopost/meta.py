"""Instagram / Threads 공식 API 게시.

Instagram 토큰: EAA... (비즈니스 통합 로그인, 만료 없음) → graph.facebook.com
               IGAA... (Instagram 로그인) → graph.instagram.com
"""
import time

import requests

IG_FB = "https://graph.facebook.com/v23.0"
IG_IG = "https://graph.instagram.com/v23.0"
TH = "https://graph.threads.net/v1.0"


class ApiError(RuntimeError):
    pass


def _call(method, url, **params):
    r = requests.request(method, url, params=params, timeout=60)
    data = r.json() if r.content else {}
    if r.status_code >= 400 or "error" in data:
        raise ApiError(f"{url} -> {r.status_code} {data}")
    return data


def _wait_ready(base, container_id, token, field="status_code", timeout=300):
    """컨테이너(특히 영상) 처리 완료 대기."""
    start = time.time()
    while time.time() - start < timeout:
        st = _call("GET", f"{base}/{container_id}", fields=field, access_token=token).get(field)
        if st in ("FINISHED", "PUBLISHED"):
            return
        if st in ("ERROR", "EXPIRED"):
            raise ApiError(f"미디어 처리 실패: {container_id} {st}")
        time.sleep(5)
    raise ApiError(f"미디어 처리 시간 초과: {container_id}")


def is_video(name: str) -> bool:
    return name.lower().endswith((".mp4", ".mov"))


# ---------------- Instagram ----------------
def instagram_post(user_id: str, token: str, media: list[tuple[str, str]], caption: str) -> str:
    """media: [(파일명, 공개URL)]. 1개=단일, 2~10개=캐러셀, 영상은 릴스."""
    IG = _ig_base(token)
    media = media[:10]
    if len(media) == 1:
        name, url = media[0]
        params = {"caption": caption, "access_token": token}
        if is_video(name):
            params.update(media_type="REELS", video_url=url)
        else:
            params.update(image_url=url)
        cid = _call("POST", f"{IG}/{user_id}/media", **params)["id"]
    else:
        children = []
        for name, url in media:
            p = {"is_carousel_item": "true", "access_token": token}
            if is_video(name):
                p.update(media_type="VIDEO", video_url=url)
            else:
                p.update(image_url=url)
            children.append(_call("POST", f"{IG}/{user_id}/media", **p)["id"])
        for c in children:
            _wait_ready(IG, c, token)
        cid = _call("POST", f"{IG}/{user_id}/media", media_type="CAROUSEL",
                    children=",".join(children), caption=caption, access_token=token)["id"]
    _wait_ready(IG, cid, token)
    return _call("POST", f"{IG}/{user_id}/media_publish", creation_id=cid, access_token=token)["id"]


def _ig_base(token: str) -> str:
    return IG_FB if token.startswith("EAA") else IG_IG


def instagram_refresh(token: str) -> str:
    if token.startswith("EAA"):  # 시스템 사용자 토큰: 만료 없음
        return token
    return _call("GET", "https://graph.instagram.com/refresh_access_token",
                 grant_type="ig_refresh_token", access_token=token)["access_token"]


# ---------------- Threads ----------------
def threads_post(user_id: str, token: str, media: list[tuple[str, str]], text: str) -> str:
    text = text[:500]
    media = media[:20]
    if not media:
        cid = _call("POST", f"{TH}/{user_id}/threads", media_type="TEXT", text=text, access_token=token)["id"]
    elif len(media) == 1:
        name, url = media[0]
        p = {"text": text, "access_token": token}
        if is_video(name):
            p.update(media_type="VIDEO", video_url=url)
        else:
            p.update(media_type="IMAGE", image_url=url)
        cid = _call("POST", f"{TH}/{user_id}/threads", **p)["id"]
    else:
        children = []
        for name, url in media:
            p = {"is_carousel_item": "true", "access_token": token}
            if is_video(name):
                p.update(media_type="VIDEO", video_url=url)
            else:
                p.update(media_type="IMAGE", image_url=url)
            children.append(_call("POST", f"{TH}/{user_id}/threads", **p)["id"])
        for c in children:
            _wait_ready(TH, c, token, field="status")
        cid = _call("POST", f"{TH}/{user_id}/threads", media_type="CAROUSEL",
                    children=",".join(children), text=text, access_token=token)["id"]
    _wait_ready(TH, cid, token, field="status")
    return _call("POST", f"{TH}/{user_id}/threads_publish", creation_id=cid, access_token=token)["id"]


def threads_refresh(token: str) -> str:
    return _call("GET", "https://graph.threads.net/refresh_access_token",
                 grant_type="th_refresh_token", access_token=token)["access_token"]
