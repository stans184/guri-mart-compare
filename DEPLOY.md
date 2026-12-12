# 배포 안내 — Lightsail + Tailscale

휴대폰(아이폰)에서 앱처럼 쓰기 위한 운영 배포 방법입니다.

```
[iPhone Safari / 홈 화면 앱] ──Tailscale(VPN, HTTPS)──▶ [Lightsail]
                                                         tailscale serve :443 → 127.0.0.1:8000
                                                         uvicorn (FastAPI + frontend/dist, 워커 1개)
                                                         data/prices.db (SQLite), .env
```

- **왜 Tailscale인가:** 이 앱에는 로그인이 없습니다. 인터넷에 공개하면 누구나 분석을 돌려 LLM 비용을 쓰게 만들 수 있습니다. Tailscale을 쓰면 내 기기에서만 접속되고, 도메인 없이 HTTPS 주소가 생깁니다.
- **왜 서버 하나, 워커 1개인가:** 대화 세션은 서버 메모리에, 가격 DB는 SQLite 파일에 있습니다.
- **공개 터널(Cloudflare Tunnel 등)을 쓰지 않는 이유:** 응답이 약 100초에서 끊기는데 분석은 1~2분 걸립니다(최대 420초). 앱에 끊긴 결과를 다시 받아 오는 기능이 있지만, 인증 문제는 그대로 남습니다.

---

## 0. 준비물

| 항목 | 내용 |
|---|---|
| Lightsail 인스턴스 | **Ubuntu 24.04 권장** (Python 3.12 기본 포함). RAM 1GB 이상 권장. 512MB면 아래 *스왑 추가*를 먼저 하세요 |
| Lightsail 고정 IP | 인스턴스를 재시작해도 IP가 바뀌지 않게 붙여 두면 SSH 설정이 편합니다 (붙여 두면 무료) |
| 방화벽 | **SSH(22)만** 열어 두면 됩니다. 8000번 포트는 열지 마세요 (서버는 127.0.0.1에만 열립니다) |
| Tailscale 계정 | https://tailscale.com (개인 비상업용 무료) |
| 맥 | 이 저장소, Node.js 20+, `.env` |

### 맥의 SSH 설정 (권장)

`~/.ssh/config`에 추가하면 아래 명령에서 `lightsail`이라는 이름으로 접속할 수 있습니다.

```
Host lightsail
  HostName <Lightsail 고정 IP>
  User ubuntu
  IdentityFile ~/.ssh/<Lightsail에서 받은 키>.pem
```

```bash
chmod 600 ~/.ssh/<Lightsail에서 받은 키>.pem
```

```bash
ssh lightsail 'uname -a && python3 -V'
```

### (512MB 인스턴스만) 스왑 추가

```bash
ssh lightsail 'sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile && echo "/swapfile none swap sw 0 0" | sudo tee -a /etc/fstab'
```

---

## 1. 첫 배포

맥의 프로젝트 루트에서 실행합니다. 테스트 → 프론트엔드 빌드 → 파일 동기화 → 서버 설정까지 한 번에 진행합니다.

```bash
./deploy/deploy.sh lightsail
```

- 서버 경로 기본값은 `~/guri-mart-compare`입니다. 바꾸려면 두 번째 인자로 줍니다.
- 서버의 `.env`, `data/`(가격 DB), `.venv`는 동기화 대상에서 빠지므로 덮어쓰거나 지우지 않습니다.
- 첫 실행에서는 "`.env`가 없습니다"라는 경고가 나옵니다. 다음 단계에서 넣습니다.

### `.env` 올리기 (최초 1회, 키를 바꿀 때)

```bash
scp .env lightsail:~/guri-mart-compare/.env
```

```bash
ssh lightsail 'chmod 600 ~/guri-mart-compare/.env && sudo systemctl restart smart-mart'
```

서버에서는 같은 주소로 서빙하므로 `ALLOWED_ORIGINS`는 바꾸지 않아도 됩니다.

---

## 2. Tailscale 연결

### 2-1. 서버

서버에 SSH로 접속한 뒤 실행합니다. 공식 설치 스크립트입니다.

```bash
ssh lightsail
```

```bash
curl -fsSL https://tailscale.com/install.sh | sh
```

```bash
sudo tailscale up
```

출력된 로그인 주소를 브라우저에서 열어 내 Tailscale 계정에 서버를 등록합니다.

### 2-2. HTTPS 켜기 (관리 콘솔, 최초 1회)

https://login.tailscale.com/admin/dns 에서 **MagicDNS**와 **HTTPS Certificates**를 켭니다.

### 2-3. 앱을 HTTPS로 중계

```bash
sudo tailscale serve --bg 8000
```

```bash
tailscale serve status
```

`https://<서버 이름>.<tailnet 이름>.ts.net` 형태의 주소가 표시됩니다. 이 주소는 내 Tailscale 기기에서만 열립니다.

> `tailscale funnel`은 **쓰지 마세요.** 같은 주소를 인터넷 전체에 공개합니다.

### 2-4. 아이폰

1. App Store에서 **Tailscale** 설치 → 같은 계정으로 로그인 → VPN 켜기
2. Safari에서 위 `https://….ts.net` 주소 열기
3. 공유 버튼 → **홈 화면에 추가** → 이제 앱처럼 실행됩니다

Tailscale VPN이 꺼져 있으면 접속되지 않습니다. 앱 설정의 *VPN On Demand*를 켜 두면 필요할 때 자동으로 연결됩니다.

---

## 3. 업데이트 배포

코드를 고친 뒤 같은 명령을 다시 실행하면 됩니다.

```bash
./deploy/deploy.sh lightsail
```

- 재시작하는 순간 진행 중이던 분석과 대화 세션은 사라집니다(서버 메모리). 가격 DB는 유지됩니다.
- 웹 앱은 `index.html`을 캐시하지 않으므로, 앱을 다시 열면 새 버전이 보입니다.

---

## 4. 운영

| 하고 싶은 일 | 명령 |
|---|---|
| 실시간 로그 | `ssh lightsail 'sudo journalctl -u smart-mart -f'` |
| 상태 | `ssh lightsail 'systemctl status smart-mart --no-pager'` |
| 재시작 | `ssh lightsail 'sudo systemctl restart smart-mart'` |
| 헬스 체크 | `ssh lightsail 'curl -s http://127.0.0.1:8000/api/health'` |
| 중계 상태 | `ssh lightsail 'tailscale serve status'` |

### 가격 DB 백업

실행 중에도 안전하게 복사하려면 SQLite 백업 API를 씁니다.

```bash
ssh lightsail "cd ~/guri-mart-compare && .venv/bin/python -c \"import sqlite3; sqlite3.connect('data/prices.db').backup(sqlite3.connect('data/prices-backup.db'))\""
```

```bash
scp lightsail:~/guri-mart-compare/data/prices-backup.db ./prices-backup.db
```

---

## 5. 문제 해결

| 증상 | 확인할 것 |
|---|---|
| `deploy.sh`가 "Python 3.11 이상이 필요" | Ubuntu 22.04 이하입니다. Ubuntu 24.04 인스턴스를 권장합니다 |
| 서버가 응답하지 않음 | `sudo journalctl -u smart-mart -n 80 --no-pager` |
| 화면은 뜨는데 분석 버튼이 비활성 | `.env`에 LLM 키가 없거나 오타 → 우측 상단 🔌에서 확인 |
| `tailscale serve`가 "Serve is not enabled" | 2-2의 HTTPS Certificates를 켜세요 (출력된 링크로도 켤 수 있습니다) |
| 아이폰에서 주소가 안 열림 | 아이폰의 Tailscale VPN이 켜져 있는지, 서버가 같은 계정(tailnet)에 있는지 |
| 화면에 API만 보이고 웹 앱이 없음 | `frontend/dist`가 서버에 없습니다. 맥에서 `deploy.sh`로 다시 배포하세요 |

---

## 개발 중 휴대폰으로 확인하기 (맥에서)

배포하지 않고 같은 와이파이에서 빠르게 볼 때 씁니다.

```bash
uvicorn api:app --reload --app-dir backend --port 8000
```

```bash
cd frontend && npm run dev
```

휴대폰에서 `http://<맥의 IP>:5173`으로 접속합니다. Vite가 네트워크 주소도 함께 출력합니다. 인증이 없으므로 집처럼 믿을 수 있는 와이파이에서만 쓰세요.
