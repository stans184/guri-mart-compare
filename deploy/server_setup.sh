#!/usr/bin/env bash
# Lightsail(Ubuntu/Debian) 서버에서 실행: Python 가상환경·의존성 설치, systemd 서비스 설치/재시작.
# 여러 번 실행해도 안전하다 (deploy.sh가 배포할 때마다 호출).
#
#   bash deploy/server_setup.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_USER="$(id -un)"
SERVICE=smart-mart
cd "$APP_DIR"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

# ---- 1. 시스템 패키지 (최초 1회만 실제로 설치됨) ---------------------------------
if ! python3 -c 'import ensurepip, venv' >/dev/null 2>&1; then
  say "python3-venv 설치"
  sudo apt-get update -y
  sudo apt-get install -y python3-venv python3-pip
fi

PY_OK=$(python3 -c 'import sys; print(int(sys.version_info >= (3, 11)))')
if [ "$PY_OK" != "1" ]; then
  echo "Python 3.11 이상이 필요합니다 (현재 $(python3 -V))." >&2
  echo "Ubuntu 24.04 인스턴스를 쓰거나, python3.11 이상을 설치한 뒤 다시 실행하세요." >&2
  exit 1
fi

# ---- 2. 가상환경 + 의존성 --------------------------------------------------------
if [ ! -x .venv/bin/python ]; then
  say "가상환경 생성 (.venv)"
  python3 -m venv .venv
fi
say "Python 의존성 설치"
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

# ---- 3. 데이터 폴더 · .env 확인 ----------------------------------------------------
mkdir -p data
chmod 700 data
if [ ! -f .env ]; then
  echo "주의: .env가 없습니다. LLM 키가 없으면 앱은 뜨지만 분석은 할 수 없습니다." >&2
  echo "      맥에서: scp .env <서버>:$APP_DIR/.env" >&2
else
  chmod 600 .env
fi
if [ ! -f frontend/dist/index.html ]; then
  echo "주의: frontend/dist가 없습니다. 웹 화면 없이 API만 뜹니다 (deploy.sh로 배포하면 함께 올라갑니다)." >&2
fi

# ---- 4. systemd 서비스 -------------------------------------------------------------
say "systemd 서비스 설치/재시작"
sed -e "s#__APP_USER__#${APP_USER}#g" -e "s#__APP_DIR__#${APP_DIR}#g" deploy/smart-mart.service \
  | sudo tee /etc/systemd/system/${SERVICE}.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable ${SERVICE} >/dev/null
sudo systemctl restart ${SERVICE}

# ---- 5. 상태 확인 ------------------------------------------------------------------
say "상태 확인"
for _ in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    curl -fsS http://127.0.0.1:8000/api/health; echo
    echo "OK: 서버가 127.0.0.1:8000 에서 실행 중입니다."
    if command -v tailscale >/dev/null 2>&1; then
      tailscale serve status 2>/dev/null || true
    else
      echo "다음 단계: Tailscale 설치 후 'sudo tailscale serve --bg 8000' (DEPLOY.md 참고)"
    fi
    exit 0
  fi
  sleep 1
done
echo "서버가 응답하지 않습니다. 로그: sudo journalctl -u ${SERVICE} -n 80 --no-pager" >&2
exit 1
