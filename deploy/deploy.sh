#!/usr/bin/env bash
# 맥에서 실행: 테스트 → 프론트엔드 빌드 → 서버로 파일 동기화 → 서버에서 server_setup.sh 실행.
#
#   ./deploy/deploy.sh <ssh 대상> [서버 경로]
#   예) ./deploy/deploy.sh lightsail                 # ~/.ssh/config 의 Host 이름
#       ./deploy/deploy.sh ubuntu@3.35.x.x ~/guri-mart-compare
#
# 옵션 환경 변수
#   SKIP_TESTS=1   백엔드 테스트 건너뛰기
#
# 서버의 .env, data/(가격 DB), .venv 는 덮어쓰거나 지우지 않는다.
set -euo pipefail

TARGET="${1:?사용법: ./deploy/deploy.sh <ssh 대상> [서버 경로]}"
REMOTE_DIR="${2:-~/guri-mart-compare}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

if [ "${SKIP_TESTS:-0}" != "1" ]; then
  say "백엔드 테스트"
  PY=.venv/bin/python; [ -x "$PY" ] || PY=python3
  "$PY" -m pytest -q
fi

say "프론트엔드 빌드"
[ -d frontend/node_modules ] || npm ci --prefix frontend --no-audit --no-fund
npm run build --prefix frontend

say "서버로 동기화: $TARGET:$REMOTE_DIR"
ssh "$TARGET" "mkdir -p $REMOTE_DIR"
rsync -az --delete \
  --exclude '.git/' \
  --include '.env.example' --exclude '.env' --exclude '.env.*' \
  --exclude 'data/' --exclude '*.db' --exclude '*.db-*' \
  --exclude '.venv/' --exclude 'venv/' \
  --exclude 'node_modules/' \
  --exclude '__pycache__/' --exclude '.pytest_cache/' \
  --exclude '.DS_Store' --exclude '.claude/' \
  ./ "$TARGET:$REMOTE_DIR/"

say "서버 설정/재시작"
ssh -t "$TARGET" "bash $REMOTE_DIR/deploy/server_setup.sh"
