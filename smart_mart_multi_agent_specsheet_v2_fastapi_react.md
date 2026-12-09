# Project Specsheet v2: Smart Mart Multi-Agent Advisor (FastAPI + React)

> **변경 요약 (v1 → v2):** 기존 `specsheet.md`의 핵심 백엔드(`db/`, `tools/`, `agents_core/`)는 그대로 유지하되, Streamlit UI(`app.py`)를 제거하고 **FastAPI(Python 백엔드) + React/TypeScript/Tailwind CSS(프론트엔드)** 구조로 전환한다.

---

## 1. 프로젝트 개요

* **트랙:** A. AI Agent 트랙 (개인 생산성 향상)
* **목적:** 사용자가 제품명 또는 카테고리를 입력하면 쿠팡, 다이소, 이마트(SSG), 롯데마트(롯데온) 등 주요 구매처의 최신 가격을 조회·갱신하고, **가격(단가)·스펙/제조사·리뷰** 관점으로 멀티 에이전트 분석을 수행해 최적의 제품과 구매처를 근거와 함께 추천하는 웹 애플리케이션.
* **핵심 요구사항 (Capstone 평가 기준):**
  1. 목표에 따른 자율적 Tool 선택 (DB 조회, 웹 검색, 단가 계산)
  2. 실행 결과에 따른 분기 처리 (데이터 만료 시 자동 갱신, 모호한 입력 시 사용자 확인 질문)
  3. 최종 추천 결과와 함께 **실행 로그(근거), 구매처별 비교 카드/테이블, 출처 URL**을 직관적인 UI로 표시

---

## 2. 기술 스택 및 환경

### Backend (기존 Python 자산 유지)
* **Language:** Python 3.11+
* **API Server:** `fastapi`, `uvicorn` (CORS 허용 설정 포함)
* **Agent Framework:** `openai-agents` (OpenAI Agents SDK)
* **LLM & Built-in Tool:** OpenAI API (`gpt-4o-mini` 또는 `gpt-4o`, `WebSearchTool`)
* **Database:** SQLite3 (`data/prices.db`)
* **Validation & Config:** `pydantic`, `python-dotenv`

### Frontend (신규)
* **Framework:** React 18+ with TypeScript (Vite 기반)
* **Styling:** Tailwind CSS
* **Icons:** `lucide-react`
* **Markdown Rendering:** `react-markdown`, `remark-gfm` (필요 시 요약/리포트 렌더링용)

---

## 3. 시스템 아키텍처

```
[React + TypeScript UI (Vite, localhost:5173)]
          │  REST API (JSON)
          ▼
[FastAPI Server (localhost:8000)]
          │
          ▼
[Orchestrator Agent (OpenAI Agents SDK)]
   ├── Price & DB Agent   ──► SQLite Tools, WebSearchTool, Calc Tool
   ├── Spec & Maker Agent ──► WebSearchTool
   └── Review Agent       ──► WebSearchTool
```

---

## 4. 백엔드 API 명세 (`backend/api.py`)

프론트엔드에서 예쁜 카드·테이블·실행 타임라인을 그릴 수 있도록 구조화된 JSON 응답을 반환한다.

### 4.1. `POST /api/chat` (에이전트 대화 및 분석 실행)
* **Request Body:**
  ```json
  {
    "session_id": "string",
    "message": "키친타월 어디서 사는 게 제일 싸?"
  }
  ```
* **Response Body:**
  ```json
  {
    "session_id": "string",
    "status": "needs_clarification | completed",
    "reply": "에이전트의 자연어 답변 또는 사용자 확인 질문",
    "recommendation": {
      "best_store": "쿠팡",
      "product_name": "코멧 순백 3겹 키친타월 150매 6롤",
      "reason": "100매당 단가가 가장 저렴하고 흡수력 리뷰가 우수함"
    },
    "comparisons": [
      {
        "store": "쿠팡",
        "product_name": "상품명",
        "price": 8900,
        "shipping_fee": 0,
        "unit_price_text": "100매당 988원",
        "maker": "제조사명",
        "pros": "장점 요약",
        "cons": "단점 요약",
        "source_url": "https://..."
      }
    ],
    "agent_logs": [
      {
        "agent": "Price & DB Agent",
        "action": "get_cached_prices('키친타월')",
        "detail": "DB 데이터 24시간 경과 확인 → WebSearchTool로 최신 가격 갱신"
      }
    ],
    "sources": [
      { "title": "출처 제목", "url": "https://..." }
    ]
  }
  ```
  * *참고:* `status`가 `"needs_clarification"`일 때는 `recommendation`과 `comparisons`가 `null` 또는 빈 배열이며, 사용자가 추가 답변을 입력하면 같은 `session_id`의 대화 컨텍스트를 이어받아 분석을 완료한다.

### 4.2. `GET /api/prices` (저장된 가격 DB 조회)
* **Query Param (Optional):** `category` (특정 카테고리 필터링)
* **Response:** `products` 테이블의 레코드 리스트 + 등록된 카테고리 목록 + 마지막 업데이트 시각.

### 4.3. `POST /api/prices/refresh` (가격 리스트 수동 최신화)
* **Request Body:** `{ "category": "키친타월" }` (`category`가 `null`이면 등록된 전체 카테고리 순회 갱신)
* **Response:** 갱신된 레코드 수, 실행 로그, 최신 `products` 리스트.

---

## 5. 프론트엔드 UI/UX 요구사항 (`frontend/`)

깔끔하고 현대적인 **대시보드 + 채팅 하이브리드 레이아웃**으로 구성한다.

### 5.1. 좌측 사이드바 (가격 DB 관리 패널)
* **추적 중인 품목 리스트:** DB에 저장된 카테고리(예: 키친타월, 주방세제, 물티슈) 칩/리스트 및 마지막 갱신 시간 표시.
* **최신화 버튼:** `[선택 품목 최신화]`, `[전체 가격 최신화]` 버튼 (로딩 스피너 및 완료 토스트 표시).
* **DB 보기 모달/탭 전환:** 현재 SQLite에 저장된 전체 가격 데이터를 깔끔한 테이블로 확인 가능.

### 5.2. 메인 영역 (에이전트 채팅 & 분석 리포트)
* **초기 웰컴 화면:** 빠른 테스트용 추천 프롬프트 버튼 제공 (예: `"키친타월 가성비 비교해줘"`, `"주방세제 추천해줘"`, `"물티슈 어디가 제일 싸?"`).
* **대화 스레드:**
  * 사용자 메시지 및 에이전트 질문(Human-in-the-loop) 표시.
  * **에이전트 실행 근거 타임라인 (접기/펼치기 가능):** 어떤 에이전트가 어떤 Tool을 호출했는지 스텝별 아이콘과 함께 표시 (A 트랙 핵심 평가 요소).
* **구조화된 최종 추천 리포트 UI:**
  * **Top Pick 하이라이트 카드:** 1순위 추천 구매처, 상품명, 단가 뱃지, 추천 이유를 강조 표시.
  * **구매처별 비교 카드/테이블:** 쿠팡·다이소·이마트·롯데마트별 가격, 배송비, 단위당 가격, 제조사, 장단점, 바로가기 링크를 한눈에 비교.
  * **참고 출처(Sources) 섹션:** 클릭 가능한 외부 링크 칩 리스트.

---

## 6. 권장 폴더 구조 (v2)

```
smart-mart-agent/
├── .env                        # OPENAI_API_KEY
├── requirements.txt            # openai-agents, fastapi, uvicorn, pydantic, python-dotenv
├── specsheet_v2.md             # 본 명세서
├── data/
│   └── prices.db               # SQLite DB (자동 생성)
├── backend/
│   ├── api.py                  # FastAPI 엔드포인트 및 CORS 설정
│   ├── db/
│   │   └── database.py         # SQLite 연결, 테이블 생성, 시드 데이터
│   ├── tools/
│   │   ├── db_tools.py         # @function_tool (DB 조회/갱신)
│   │   └── calc_tools.py       # @function_tool (단위 가격/배송비 계산)
│   └── agents_core/
│       ├── sub_agents.py       # Price, Spec/Maker, Review 에이전트 정의
│       └── orchestrator.py     # Orchestrator 에이전트, 세션 관리, 구조화 응답 생성
└── frontend/
    ├── package.json
    ├── vite.config.ts          # /api 프록시 설정 (localhost:8000)
    ├── tailwind.config.js
    └── src/
        ├── App.tsx             # 메인 레이아웃 (사이드바 + 채팅/리포트 영역)
        ├── types/api.ts        # API 요청/응답 TypeScript 인터페이스
        ├── api/client.ts       # fetch 기반 API 호출 함수
        └── components/
            ├── Sidebar.tsx           # 추적 품목 리스트 & 가격 최신화 버튼
            ├── PriceDbModal.tsx      # SQLite 가격 테이블 뷰어
            ├── ChatMessage.tsx       # 대화 말풍선
            ├── AgentLogsTimeline.tsx # 에이전트/Tool 실행 근거 타임라인
            └── ComparisonReport.tsx  # Top Pick 카드 + 구매처 비교 테이블 + 출처
```

---

## 7. 구현 시 주의사항 (Constraints)

1. **기존 Python 로직 재사용:** v1 작업으로 이미 생성된 `db/`, `tools/`, `agents_core/` 코드는 버리지 말고 `backend/` 하위로 정리해 재사용한다. Streamlit(`app.py`) 관련 코드와 의존성만 제거한다.
2. **직접 크롤링 금지 & Python 단가 계산 강제:** v1 원칙 동일 (`WebSearchTool` + `calculate_unit_price` 필수).
3. **세션 상태 관리:** FastAPI 서버 메모리에 `session_id`별 대화 히스토리를 간단히 딕셔너리로 유지해, Human-in-the-loop 추가 질문 후 이어지는 대화가 끊기지 않게 처리한다.
4. **로컬 실행 편의성:** `vite.config.ts`에서 `/api` 요청을 `http://localhost:8000`으로 프록시 설정해 CORS 이슈를 최소화하고, 루트 `README.md`에 백엔드/프론트엔드 실행 명령어를 명확히 적어둔다.

---

## 8. Claude Code 단계별 전환 및 구현 계획

1. **Phase 1 (백엔드 정리 및 FastAPI 래핑):** 기존 Python 모듈을 `backend/` 구조로 정리하고, `backend/api.py`(`/api/chat`, `/api/prices`, `/api/prices/refresh`) 구현 및 `uvicorn`으로 Swagger(`/docs`) 테스트.
2. **Phase 2 (프론트엔드 초기화):** `frontend/`에 Vite + React + TypeScript + Tailwind CSS + `lucide-react` 세팅 및 API 프록시 구성.
3. **Phase 3 (UI 컴포넌트 구현):** 사이드바(DB 현황/최신화), 채팅 인터페이스, 에이전트 실행 로그 타임라인, 최종 추천 카드 및 비교표 컴포넌트 구현.
4. **Phase 4 (통합 테스트 및 시연 폴리싱):** 대표 3개 품목(키친타월, 주방세제, 물티슈)으로 대화 분기(되묻기) → 가격 자동 갱신 → 비교 리포트 출력까지 End-to-End 검증.