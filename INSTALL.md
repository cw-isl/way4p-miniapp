# WAY4P 미니앱 패키지 v1.0 — 설치 안내

구성: `index.html`(화면) · `app.py`(백엔드) · `jsQR.min.js`(QR 스캔, jsQR 1.4.0 Apache-2.0) · `SHA256SUMS.txt`

1. 이 `.zip`을 내 피클 채팅에 첨부하고, 아래 설치 요청 문구를 보냅니다.
   > 첨부한 way4p-miniapp-v1.0.zip의 압축을 풀고 way4p-miniapp/index.html로 내 WAY4P 미니앱을 설치해 줘.
2. 피클이 실행하는 명령: `mini-app create way4p-miniapp/index.html --icon 🖥️ --received`
   - 외부 패키지이므로 `--received` 필수 · 최초 1회 앱에서 **신뢰 허용** 탭을 눌러야 백엔드가 켜집니다.
3. 미니앱 첫 화면에서 **8자리 연결 코드** 또는 **QR 스캔**으로 본인 `https://way4p.duckdns.org` 계정에 연결합니다.
   - 연결 코드는 웹 대시보드에서 발급하며 10분간 1회만 쓸 수 있습니다.
4. 연결 후에는 **연결기기 · 로그 · 연결** 3탭을 씁니다. 하루 30분 무료 체험은 매일 00:00(KST) 초기화됩니다.
5. 연결 상태를 담는 `rdp4p.sqlite3` 파일은 첫 실행 때 자동 생성된 폴더에 만들어지며, 연결된 API 키는 화면으로 전달되지 않습니다.
