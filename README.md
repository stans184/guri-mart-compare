# Smart Mart Multi-Agent Advisor (FastAPI + React)

쿠팡·다이소·이마트·롯데마트의 생필품 가격을 조회·갱신하고, **가격(단가)·스펙/제조사·리뷰** 관점의 멀티 에이전트 분석으로 최적의 구매처를 근거·출처와 함께 추천합니다. 아이폰 Safari에서 **공유 → 홈 화면에 추가**하면 앱처럼 실행됩니다(PWA).

```
[React + TS (PWA) :5173] ──/api──▶ [FastAPI :8000] ──▶ Orchestrator Agent
                                                     ├─ Price & DB Agent   1) SQLite 24h 캐시
                                                     │                     2) 정형 API·MCP (설정된 것만)
                                                     │                     3) web_search 보완
                                                     │                     4) Python 단가 계산 → SQLite 저장
                                                     ├─ Spec & Maker Agent (web_search · update_product_maker)
                                                     └─ Review Agent       (web_search)
```

## 빠른 시작

준비물: Python 3.11+, Node.js 20+

```bash
cp .env.example .env        # 필요한 키만 채우기 (최소: LLM 키 하나)
pip install -r requirements.txt
uvicorn api:app --reload --app-dir backend --port 8000      # 백엔드 (Swagger: http://localhost:8000/docs)

cd frontend && npm install && npm run dev                   # 프론트엔드 (http://localhost:5173)
```

> **`.env`와 `*.db` 파일은 절대 커밋하지 마세요.** 둘 다 `.gitignore`에 들어 있습니다. 푸시 전에는 `python scripts/security_audit.py`로 확인하세요.

### `.env` 설정 (모두 서버 전용, 비워 둔 항목은 자동으로 건너뜀)

| 변수 | 용도 |
|---|---|
| `LLM_PROVIDER` | `openai`(기본) 또는 `gemini` — 이 값 하나로 전환 |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | OpenAI (기본 모델 `gpt-4o-mini`), 웹 검색은 호스티드 `WebSearchTool` |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Gemini OpenAI 호환 엔드포인트 (기본 `gemini-4-hydrogen`), 웹 검색은 Google Search Grounding |
| `COUPANG_ACCESS_KEY`, `COUPANG_SECRET_KEY` | 쿠팡 파트너스 상품 검색 API (HMAC 서명, **서버에서 시간당 9회로 제한**) |
| `CHAMPRICE_API_KEY` | 한국소비자원 참가격 (공공데이터포털 Decoding 키 · 대형마트 오프라인 조사가·할인·1+1, 약 2주 간격 조사) |
| `KAMIS_API_KEY`, `KAMIS_CERT_ID` | aT KAMIS 농축수산물 일별 소매 시세 |
| `SEOUL_PRICE_API_KEY` / `GG_PRICE_API_KEY` | 서울시 생필품·농수축산물 조사가 / 경기도 품목별 소비자물가지수(판매가 아님, 추세 참고용) |
| `DAISO_MCP_ENABLED=true` | 다이소·올리브영·편의점 공개 MCP (`https://mcp.aka.page/mcp`, 키 불필요) |
| `COUPANG_MCP_URL` | 비공식 쿠팡 MCP (Streamable HTTP, https만 허용) |
| `ALLOWED_ORIGINS` | CORS 허용 출처 (기본 `http://localhost:5173`) |

설정·연결 상태는 화면 우측 상단 🔌 버튼(또는 `GET /api/config`)에서 확인합니다. 키 값은 어디에도 내려주지 않고 `configured: true/false`만 보여줍니다.

### 휴대폰에서 쓰기 (배포)

`npm run build` 결과(`frontend/dist`)가 있으면 FastAPI가 같은 주소에서 웹 앱도 서빙합니다. 운영은 **Lightsail + Tailscale**(내 기기에서만 HTTPS 접속)을 권장하며, `./deploy/deploy.sh <ssh 대상>` 한 번으로 배포됩니다. 자세한 절차는 [DEPLOY.md](DEPLOY.md)를 보세요.

개발 중에는 Vite가 같은 와이파이에도 열리므로(`host: true`) 휴대폰에서 `http://<맥 IP>:5173`으로 바로 확인할 수 있습니다.

### 테스트

```bash
python -m pytest                       # 백엔드 테스트 (LLM·외부 API 호출 없음)
cd frontend && npm run build           # 타입 검사 + 프로덕션 빌드
python scripts/security_audit.py       # 푸시 전 보안 감사 체크리스트
python backend/cli.py --seed "주방세제 추천해줘"   # 실제 API로 End-to-End 실행
```

## API

| Method | Path | 설명 |
|---|---|---|
| POST | `/api/chat` | `{session_id, message(≤100자)}` → `needs_clarification`(확인 질문) 또는 `completed`(추천 리포트) |
| GET | `/api/chat/{session_id}/result` | 마지막 분석 결과 재조회 (모바일 백그라운드 전환 등으로 응답 연결이 끊겼을 때) |
| GET | `/api/chat/{session_id}/logs?since=N` | 실행 중인 분석의 근거 로그 (실시간 타임라인) |
| DELETE | `/api/chat/{session_id}` | 세션 대화 초기화 |
| GET | `/api/prices?category=` | 저장된 가격 레코드(출처 `source_type` 포함) + 추적 품목 |
| POST | `/api/prices/refresh` | `{category}` 강제 최신화, `null`이면 전체 |
| GET | `/api/prices/refresh/logs?since=N` | 최신화 실시간 로그 |
| POST | `/api/prices/seed` | 시연용 `[샘플]` 데이터 로드 |
| GET | `/api/config` | 활성 LLM(프로바이더·모델)과 데이터 소스별 `configured`/`connected` 불리언 |
| GET | `/api/health` | 서버 상태 |

## 데이터 신뢰성 원칙

- **숫자는 Python이 확정**: 에이전트는 후보 상품만 고르고, 가격·배송비·단가·데이터 출처는 DB 레코드와 `compute_unit_price`로 채웁니다. 최종 응답의 숫자도 이 값으로 덮어씁니다.
- **출처 검증**:
  - 정형 API·MCP 결과는 서버가 `offer_id`로 등록하고, 에이전트는 `save_offer(offer_id, 수량)`으로만 저장합니다(가격·URL을 옮겨 적지 않음).
  - 웹 검색 결과는 이번 실행 검색 결과에 실제로 나온 해당 구매처 도메인 URL만 저장됩니다.
- **샘플 데이터**: `[샘플]` 레코드는 시연용이라 방금 넣었어도 24시간 캐시로 인정하지 않고 항상 갱신 대상입니다 (실제 조회가 모두 실패할 때만 만료 캐시로 표시).
- **호출 상한**: 정형 소스(API/MCP)는 실행마다 소스당 4회, 같은 검색어 재호출은 차단합니다. 쿠팡 파트너스는 별도로 시간당 9회 (SQLite 기록).
- **거부 규칙**: 대상 4개 구매처 외 쇼핑몰, `[샘플]` 재저장, 홈페이지 URL, 상품명 표기와 다른 수량은 저장하지 않습니다.
- **결측 처리**: 확인되지 않은 구매처는 지어내지 않고 "해당 구매처 취급 정보 없음"으로 표시합니다. KAMIS·올리브영·편의점처럼 비교 대상이 아닌 값은 "공공 시세 참고"로만 보여줍니다.
- **Fallback**: 키 미설정·호출 실패·호출 한도 도달 시 앱은 멈추지 않고 웹 검색으로 보완합니다.
- **시간 제한**: 모델 호출 1회 150초, 분석 1회 420초, 품목 최신화 1회 300초.

## 보안 설계

- 모든 외부 API·LLM 호출은 백엔드에서만 합니다. 프론트엔드는 `VITE_*` 변수를 쓰지 않으며 번들에 키가 없습니다.
- 공공 API 인증키(쿼리 `serviceKey`, `p_cert_key`, 서울시 URL 경로 키)와 쿠팡 HMAC 헤더는 로그·에러 메시지에서 마스킹합니다(`backend/security.py`). 에러 응답에는 스택 트레이스·환경 정보를 넣지 않습니다.
- SQLite 쿼리는 모두 `?` 파라미터 바인딩을 씁니다.
- CORS는 `ALLOWED_ORIGINS`로 제한하고 `allow_credentials`는 끕니다(`*`는 무시).
- MCP URL은 서버 `.env`에서만 읽고(https만), 요청으로 외부 URL을 받는 경로가 없습니다. MCP 도구는 그대로 노출하지 않고 래퍼가 상품명·가격만 추려 에이전트에 넘깁니다.
- 프론트엔드는 `dangerouslySetInnerHTML`을 쓰지 않고, 링크는 `http(s)`만 `target="_blank" rel="noopener noreferrer"`로 렌더링합니다. 마크다운의 원시 HTML은 버립니다.
- 검색어는 100자, `session_id`는 영숫자 패턴으로 검증합니다.

## 폴더 구조

```
├── .env.example · requirements.txt · pytest.ini · README.md
├── scripts/security_audit.py      # 푸시 전 보안 감사
├── deploy/                        # deploy.sh(맥→서버), server_setup.sh, systemd 서비스 (DEPLOY.md)
├── backend/
│   ├── api.py                     # FastAPI, CORS, 에러 처리, MCP lifespan
│   ├── llm_config.py              # LLM_PROVIDER 스위치 (get_model / get_search_tool / get_system_config)
│   ├── security.py                # URL·헤더·키 마스킹, 로그 필터
│   ├── schemas.py                 # 요청/응답 스키마 + 입력 검증
│   ├── db/database.py · db/api_usage.py   # 스키마·시드 / 호출 한도·API 캐시
│   ├── tools/
│   │   ├── db_tools.py            # 캐시 조회, upsert, save_offer, 제조사 기록
│   │   ├── calc_tools.py          # Python 단가 계산
│   │   ├── coupang_source.py      # 쿠팡 파트너스 API (HMAC, Rate Limiter)
│   │   ├── public_mart_apis.py    # 참가격 · KAMIS · 서울/경기 물가
│   │   ├── mcp_connectors.py      # 다이소·쿠팡 MCP
│   │   └── sources.py             # 설정된 소스만 에이전트 도구로 활성화
│   ├── agents_core/               # Orchestrator, 하위 에이전트, 가격 확정 파이프라인, 로그 훅
│   └── tests/
└── frontend/                      # Vite + React + TS + Tailwind (PWA, 모바일 퍼스트)
    ├── public/manifest.webmanifest · public/icons/
    └── src/components/            # AppChrome(헤더·탭바·소스 시트), ComparisonReport, PriceDbView, ...
```

## 참고

- 세션 히스토리는 서버 메모리에만 있어 서버를 재시작하면 대화가 초기화됩니다(가격 DB는 유지).
- 분석 1회에 보통 1~2분, 수만~10만 토큰이 듭니다.
- 쿠팡 파트너스 API 결과 링크는 제휴 링크이며, 화면에 수수료 고지 문구를 표시합니다.
