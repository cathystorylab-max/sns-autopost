# sns-autopost

구글 드라이브 `SNS자동업로드` 폴더의 예약 게시물을 3시간마다 확인해 인스타그램·스레드·핀터레스트에 게시합니다.

- 폴더 이름 = 예약 시각 (한국시간) 예: `26.01.01-19:00:00`
- 안에 플랫폼 폴더: `인스타그램` / `스레드` / `핀터레스트`
- 각 폴더: 이미지·영상(파일 이름 순서) + `caption.txt`

필요한 GitHub Secrets: `GDRIVE_SA_JSON`, `DRIVE_ROOT_ID`, `IG_USER_ID`, `IG_TOKEN`, `THREADS_USER_ID`, `THREADS_TOKEN`, (핀터레스트 승인 후) `PINTEREST_APP_ID`, `PINTEREST_APP_SECRET`, `PINTEREST_REFRESH_TOKEN`, `PINTEREST_BOARD_ID`
