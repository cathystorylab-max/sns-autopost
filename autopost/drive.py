"""Google Drive 접근 (서비스 계정).

구조:
  SNS자동업로드/                       <- ROOT (DRIVE_ROOT_ID)
    26.01.01-19:00:00/                 <- 게시 예약 시각 (한국시간, YY.MM.DD-HH:MM:SS)
      인스타그램/  1.png 2.jpg ... caption.txt
      스레드/      ...
      핀터레스트/  ...
      X/           ...                 (X 는 현재 미사용)
    000_예시_.../                      <- 날짜 형식이 아니면 무시
    _state/                            <- 게시 기록 (자동 관리)
"""
import io
import json
import re
from datetime import datetime, timedelta, timezone

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

SCOPES = ["https://www.googleapis.com/auth/drive"]
FOLDER_MIME = "application/vnd.google-apps.folder"
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_EXT = (".mp4", ".mov")
KST = timezone(timedelta(hours=9))

# 게시물 폴더 이름: 26.01.01-19:00:00 (초 생략, 공백·_ 구분자도 허용)
DATE_RE = re.compile(
    r"^(\d{2}|\d{4})\.(\d{1,2})\.(\d{1,2})[-_ ](\d{1,2})[:.](\d{2})(?:[:.](\d{2}))?$"
)

# 플랫폼 폴더 이름 (대소문자 무시)
PLATFORM_ALIASES = {
    "instagram": {"instagram", "insta", "ig", "인스타", "인스타그램"},
    "threads": {"threads", "thread", "스레드", "쓰레드"},
    "pinterest": {"pinterest", "pin", "핀터레스트", "핀터"},
    "x": {"x", "twitter", "트위터", "엑스"},
}


def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def parse_schedule(name: str) -> datetime | None:
    m = DATE_RE.match(name.strip())
    if not m:
        return None
    y, mo, d, h, mi, s = m.groups()
    year = int(y) + (2000 if len(y) == 2 else 0)
    try:
        return datetime(year, int(mo), int(d), int(h), int(mi), int(s or 0), tzinfo=KST)
    except ValueError:
        return None


def platform_of(folder_name: str) -> str | None:
    n = folder_name.strip().lower()
    for key, names in PLATFORM_ALIASES.items():
        if n in names:
            return key
    return None


class Drive:
    def __init__(self, sa_info: dict, root_id: str):
        creds = service_account.Credentials.from_service_account_info(sa_info, scopes=SCOPES)
        self.svc = build("drive", "v3", credentials=creds, cache_discovery=False)
        self.root_id = root_id

    def _list(self, parent: str, mime: str | None = None):
        q = f"'{parent}' in parents and trashed = false"
        if mime:
            q += f" and mimeType = '{mime}'"
        items, token = [], None
        while True:
            r = self.svc.files().list(
                q=q, pageToken=token, pageSize=200,
                fields="nextPageToken, files(id, name, mimeType, size)",
            ).execute()
            items += r.get("files", [])
            token = r.get("nextPageToken")
            if not token:
                return items

    def scheduled_posts(self):
        """[(예약시각, 폴더)] 를 예약시각 순으로. 날짜 형식이 아닌 폴더는 무시."""
        out = []
        for f in self._list(self.root_id, FOLDER_MIME):
            when = parse_schedule(f["name"])
            if when:
                out.append((when, f))
        return sorted(out, key=lambda x: (x[0], x[1]["name"]))

    def platform_folders(self, post_folder_id: str) -> dict:
        """{플랫폼: 폴더} — 인식 못한 이름의 폴더는 무시."""
        res = {}
        for f in self._list(post_folder_id, FOLDER_MIME):
            p = platform_of(f["name"])
            if p and p not in res:
                res[p] = f
        return res

    def platform_content(self, folder_id: str):
        """(미디어 목록[이름순], 캡션). 캡션은 caption.txt 우선, 없으면 첫 .txt."""
        files = self._list(folder_id)
        media = sorted(
            [f for f in files if f["name"].lower().endswith(IMAGE_EXT + VIDEO_EXT)],
            key=lambda f: natural_key(f["name"]),
        )
        txts = sorted([f for f in files if f["name"].lower().endswith(".txt")],
                      key=lambda f: (f["name"].lower() != "caption.txt", natural_key(f["name"])))
        caption = self.read_text(txts[0]["id"]) if txts else ""
        return media, caption

    def read_bytes(self, file_id: str) -> bytes:
        buf = io.BytesIO()
        dl = MediaIoBaseDownload(buf, self.svc.files().get_media(fileId=file_id))
        done = False
        while not done:
            _, done = dl.next_chunk()
        return buf.getvalue()

    def read_text(self, file_id: str) -> str:
        text = self.read_bytes(file_id).decode("utf-8-sig")
        return text.replace("\r\n", "\n").replace("\r", "\n").strip()

    # ---- 공개 링크 (Meta API는 공개 URL에서 미디어를 가져감) ----
    def make_public(self, file_id: str) -> str:
        perm = self.svc.permissions().create(
            fileId=file_id, body={"type": "anyone", "role": "reader"}, fields="id"
        ).execute()
        return perm["id"]

    def remove_permission(self, file_id: str, perm_id: str):
        try:
            self.svc.permissions().delete(fileId=file_id, permissionId=perm_id).execute()
        except Exception as e:  # 정리 실패는 게시 결과에 영향 없음
            print(f"  [warn] 공개 링크 해제 실패: {e}")

    @staticmethod
    def public_url(file_id: str) -> str:
        return f"https://drive.usercontent.google.com/download?id={file_id}&export=download"

    # ---- 상태 파일 (_state 폴더 안 JSON, 사용자가 미리 만든 파일을 갱신) ----
    def _state_file(self, name: str):
        st = [f for f in self._list(self.root_id, FOLDER_MIME) if f["name"] == "_state"]
        if not st:
            raise RuntimeError("드라이브에 _state 폴더가 없습니다.")
        for f in self._list(st[0]["id"]):
            if f["name"] == name:
                return f
        # 서비스 계정은 저장 용량이 없어 개인 드라이브에 새 파일을 만들 수 없음
        raise RuntimeError(f"드라이브 _state/{name} 파일이 없습니다. 내용이 {{}} 인 파일을 만들어 주세요.")

    def load_json(self, name: str) -> dict:
        return json.loads(self.read_text(self._state_file(name)["id"]) or "{}")

    def save_json(self, name: str, data: dict):
        body = io.BytesIO(json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
        media = MediaIoBaseUpload(body, mimetype="application/json")
        self.svc.files().update(fileId=self._state_file(name)["id"], media_body=media).execute()
