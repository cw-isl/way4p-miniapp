# WAY4P 미니앱 · Pickle Mini-App (v1.0)

**내 피클이 어디든 갈 수 있게 — 내 Windows PC를 안전하게 연결하는 개인용 Pickle 미니앱 패키지입니다.**

*English:* WAY4P is a clean package for a personal Pickle mini-app that safely connects your own Pickle assistant to your Windows PC. Daily 30-minute free trial. No account data, API keys, or personal information are included in this repository.

---

## WAY4P 소개

WAY4P는 내 Pickle이 내 Windows PC에 안전하게 연결되어 원격으로 화면을 보고 조작할 수 있게 해 주는 서비스입니다.

- **하루 30분 무료 체험** — 가입하면 매일 30분(00:00 KST 초기화) 동안 실제 사용한 시간만 차감됩니다.
- **미니앱 3탭** — `연결기기` · `로그` · `연결` (기기 추가·제거와 결제는 웹 대시보드에서)
- **간편 연결** — 웹 대시보드에서 받은 **8자리 연결 코드** 또는 **QR 스캔**으로 내 계정에 연결 (코드는 10분간 1회용)
- **개인 정보 보호** — 연결된 API 키는 미니앱 백엔드에만 보관되며 화면으로 전달되지 않습니다.

공식 서비스: <https://way4p.duckdns.org/>

## 파일 구성

| 파일 | 크기 | 설명 |
| --- | ---: | --- |
| `index.html` | 65,786 B | 미니앱 화면 (연결기기 · 로그 · 연결 3탭, QR 스캔 UI) |
| `app.py` | 36,977 B | 미니앱 백엔드 (Flask, WAY4P 서버와 중계, SQLite에 연결 정보 보관) |
| `jsQR.min.js` | 130,594 B | QR 코드 스캔 라이브러리 jsQR 1.4.0 (Apache-2.0) |
| `INSTALL.md` | 1,197 B | 짧은 설치 안내 |
| `SHA256SUMS.txt` | 305 B | 파일별 SHA-256 체크섬 |

배포 패키지 `way4p-miniapp-v1.0.zip` (75,261 B)은 위 5개 파일을 `way4p-miniapp/` 폴더 아래에 담은 것입니다.

## 설치 방법 (3단계)

### 1. 패키지 다운로드

[Releases 최신](https://github.com/cw-isl/way4p-miniapp/releases/latest)에서 `way4p-miniapp-v1.0.zip`을 다운로드합니다. (또는 이 저장소의 파일을 그대로 사용해도 됩니다.)

### 2. 내 피클 채팅에 `.zip` 첨부 후 요청

내 피클 채팅에 `way4p-miniapp-v1.0.zip`을 첨부하고, 아래 문구를 그대로 보내면 됩니다.

> 첨부한 way4p-miniapp-v1.0.zip 패키지의 index.html, app.py, jsQR.min.js를 그대로 써서 내 계정에 개인용 WAY4P 미니앱을 만들어 주세요.

- 외부 패키지이므로 최초 1회 앱에서 **신뢰 허용**을 눌러야 백엔드가 켜집니다.
- 참고: 피클이 실행하는 명령은 `mini-app create way4p-miniapp/index.html --icon 🖥️ --received` 입니다. (`INSTALL.md` 참고)

### 3. WAY4P 회원가입 → 연결

1. [WAY4P 회원가입](https://way4p.duckdns.org/signup)에서 계정을 만들고 웹 대시보드에서 **연결 코드**를 발급받습니다.
2. 미니앱 첫 화면에서 **📷 QR 스캔** 또는 **연결 코드(8자리)** 입력으로 내 계정에 연결합니다.
3. 대시보드에서 `WAY4P-Setup-<기기>.cmd`를 받아 Windows PC에서 실행하면 연결된 기기가 미니앱 `연결기기` 탭에 표시됩니다.

## 바로가기

| | |
| --- | --- |
| 홈 | <https://way4p.duckdns.org/> |
| 회원가입 | <https://way4p.duckdns.org/signup> |
| 사용 매뉴얼 | <https://way4p.duckdns.org/manual> |
| 직접 다운로드 | <https://way4p.duckdns.org/miniapp> |
| 이용약관 | <https://way4p.duckdns.org/terms> |
| 개인정보처리방침 | <https://way4p.duckdns.org/privacy> |

## 무결성 확인 (SHA-256)

`way4p-miniapp-v1.0.zip` (75,261 bytes)

```text
f26a665a6b97024d608b61c529500d013d326df87538c87672c6e966ee5c605b  way4p-miniapp-v1.0.zip
```

파일별 체크섬 (`SHA256SUMS.txt`)

```text
a3083616aef19ffbfaf2cc84aa96dbae1b88211beb388117d1d39e4b4387f428  index.html
a85a55bd357f851f0665bbbe3e9c26b8681a043934721c44d42c80e8369886bc  app.py
32214c74ee92d37de6d88276987690d996ce757668e82ca1709dba5e0be9fcce  jsQR.min.js
fb773db4dcc3ffaad5b73347c3fe63fb64dfe2cf02b8cd2c2b1715af28260f8c  INSTALL.md
```

확인 방법

```bash
# Linux / macOS — zip 해시
sha256sum way4p-miniapp-v1.0.zip

# 압축을 푼 폴더에서 파일별 체크섬 검증
sha256sum -c SHA256SUMS.txt
```

```powershell
# Windows PowerShell — zip 해시
Get-FileHash .\way4p-miniapp-v1.0.zip -Algorithm SHA256
```

## 보안·개인정보 안내

- 이 저장소와 Release의 패키지는 **클린 패키지**입니다. 계정 정보, 이메일, API 키, 토큰, 접속 로그, 서버 내부 정보는 들어 있지 않습니다.
- 연결에 쓰이는 API 키는 각 사용자의 피클 미니앱 백엔드(SQLite)에만 보관되며, 미니앱 화면으로는 전달되지 않습니다.
- 미니앱은 사용자 본인의 WAY4P 계정에만 연결되며, 연결 코드는 웹 대시보드에서 발급하는 10분간 1회용 코드입니다.
- `jsQR.min.js`는 jsQR 1.4.0 (Apache-2.0) 라이브러리입니다.

## 저장소

- GitHub: <https://github.com/cw-isl/way4p-miniapp>
- Releases: <https://github.com/cw-isl/way4p-miniapp/releases>
