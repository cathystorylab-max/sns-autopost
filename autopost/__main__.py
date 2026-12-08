"""드라이브의 예약 폴더를 읽어 예약 시각에 각 플랫폼에 게시.

실행 주기: 3시간마다 (GitHub Actions).
  - 새 폴더를 발견하면 기록에 "scheduled" 로 등록.
  - 예약 시각이 이번 실행 ~ 다음 실행 사이면, 그 시각까지 기다렸다가 게시.
  - 예약 시각이 지났으면 바로 게시. 단 MAX_LATE_HOURS 보다 오래 지난 것은 "expired" 처리.
중복 방지: 드라이브 _state/ledger_cloud.json
  - 게시 직전 "pending" 저장 → 성공 "done". API 오류(게시 안 됨)는 기록을 되돌려 다음 실행에 재시도.
  - "pending" 으로 남은 항목(실행이 중간에 죽음)은 자동 재시도하지 않음.
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta

from . import meta, pinterest, x
from .drive import KST, Drive

LEDGER = "ledger_cloud.json"
TOKENS = "tokens.json"
ENABLED = [p.strip() for p in os.environ.get("PLATFORMS", "instagram,threads,pinterest").split(",") if p.strip()]
WINDOW_HOURS = float(os.environ.get("WINDOW_HOURS", "3"))
MAX_LATE_HOURS = float(os.environ.get("MAX_LATE_HOURS", "72"))
DRY_RUN = os.environ.get("DRY_RUN") == "1"


def now():
    return datetime.now(KST)


def stamp():
    return now().isoformat(timespec="seconds")


def load_tokens(drive: Drive) -> dict:
    """드라이브에 저장된(갱신된) 토큰 우선, 없으면 GitHub Secrets 값. 7일마다 갱신."""
    saved = drive.load_json(TOKENS)
    tok = {
        "instagram": saved.get("instagram") or os.environ.get("IG_TOKEN", ""),
        "threads": saved.get("threads") or os.environ.get("THREADS_TOKEN", ""),
        "refreshed_at": saved.get("refreshed_at"),
    }
    last = datetime.fromisoformat(tok["refreshed_at"]) if tok["refreshed_at"] else None
    if DRY_RUN or (last and now() - last < timedelta(days=7)):
        return tok
    changed = False
    for key, fn in (("instagram", meta.instagram_refresh), ("threads", meta.threads_refresh)):
        if tok[key]:
            try:
                tok[key] = fn(tok[key])
                changed = True
            except Exception as e:
                print(f"[warn] {key} 토큰 갱신 실패(기존 토큰 사용): {e}")
    if changed:
        tok["refreshed_at"] = stamp()
        merged = drive.load_json(TOKENS)
        merged.update(tok)
        drive.save_json(TOKENS, merged)
        print("토큰 갱신 완료")
    return tok


def publish(drive: Drive, platform: str, media: list, caption: str, tokens: dict) -> str:
    if platform == "x":
        x.login(drive, TOKENS)
        return x.post([(m["name"], drive.read_bytes(m["id"])) for m in media], caption)
    if platform == "pinterest":
        imgs = [(m["name"], drive.read_bytes(m["id"])) for m in media
                if not m["name"].lower().endswith((".mp4", ".mov"))]
        if not imgs:
            raise RuntimeError("핀터레스트는 현재 이미지만 지원")
        return pinterest.post(imgs, caption)

    perms = {m["id"]: drive.make_public(m["id"]) for m in media}
    try:
        urls = [(m["name"], Drive.public_url(m["id"])) for m in media]
        if platform == "instagram":
            return meta.instagram_post(os.environ["IG_USER_ID"], tokens["instagram"], urls, caption)
        if platform == "threads":
            return meta.threads_post(os.environ["THREADS_USER_ID"], tokens["threads"], urls, caption)
        raise RuntimeError(f"지원하지 않는 플랫폼: {platform}")
    finally:
        for fid, perm in perms.items():
            drive.remove_permission(fid, perm)


def ready(platform: str) -> bool:
    if platform == "instagram":
        return bool(os.environ.get("IG_USER_ID") and (os.environ.get("IG_TOKEN")))
    if platform == "threads":
        return bool(os.environ.get("THREADS_USER_ID") and os.environ.get("THREADS_TOKEN"))
    if platform == "pinterest":
        return pinterest.configured()
    if platform == "x":
        return x.configured()
    return False


def main():
    drive = Drive(json.loads(os.environ["GDRIVE_SA_JSON"]), os.environ["DRIVE_ROOT_ID"])
    ledger = drive.load_json(LEDGER)
    start = now()
    horizon = start + timedelta(hours=WINDOW_HOURS)
    active = [p for p in ENABLED if ready(p)]
    print(f"실행 {start:%Y-%m-%d %H:%M} KST / 사용 플랫폼: {active}")

    # 1) 새 폴더 등록(예약) + 이번 실행에서 처리할 작업 목록
    jobs = []
    for when, folder in drive.scheduled_posts():
        entry = ledger.setdefault(folder["id"], {})
        entry["folder"] = folder["name"]
        entry["scheduled_at"] = when.isoformat()
        for platform, pf in drive.platform_folders(folder["id"]).items():
            if platform not in ENABLED:
                continue
            rec = entry.get(platform)
            if rec is None:
                entry[platform] = rec = {"status": "scheduled", "registered_at": stamp()}
                print(f"[예약 등록] {folder['name']} / {platform}")
            if rec["status"] != "scheduled" or platform not in active:
                continue
            if when < start - timedelta(hours=MAX_LATE_HOURS):
                entry[platform] = {"status": "expired", "at": stamp()}
                print(f"[만료] {folder['name']} / {platform}: 예약 시각이 {MAX_LATE_HOURS:.0f}시간 넘게 지남")
                continue
            if when <= horizon:
                jobs.append((when, folder, platform, pf))
    if not DRY_RUN:
        drive.save_json(LEDGER, ledger)

    # 2) 예약 시각 순으로 게시 (미래면 그 시각까지 대기)
    failures = 0
    for when, folder, platform, pf in sorted(jobs, key=lambda j: (j[0], j[1]["name"], j[2])):
        wait = (when - now()).total_seconds()
        if wait > 0:
            print(f"대기 {wait/60:.0f}분 → {folder['name']} / {platform}")
            if not DRY_RUN:
                time.sleep(wait)
        media, caption = drive.platform_content(pf["id"])
        if not media and platform not in ("threads", "x"):
            print(f"[건너뜀] {folder['name']} / {platform}: 사진·영상 없음")
            ledger[folder["id"]][platform] = {"status": "skipped_no_media", "at": stamp()}
            continue
        print(f"[게시] {folder['name']} / {platform} (미디어 {len(media)}개)")
        if DRY_RUN:
            continue
        ledger[folder["id"]][platform] = {"status": "pending", "at": stamp()}
        drive.save_json(LEDGER, ledger)
        try:
            pid = publish(drive, platform, media, caption, load_tokens(drive) if platform in ("instagram", "threads") else {})
            ledger[folder["id"]][platform] = {"status": "done", "id": pid, "at": stamp()}
            print(f"  완료")
        except Exception as e:
            ledger[folder["id"]][platform] = {"status": "scheduled", "last_error": str(e)[:300], "at": stamp()}
            failures += 1
            print(f"  실패: {e}")
        drive.save_json(LEDGER, ledger)

    print(f"끝: 게시 시도 {len(jobs)}건, 실패 {failures}건")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
