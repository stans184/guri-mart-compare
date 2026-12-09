# Project Specsheet: Smart Mart Multi-Agent Advisor

## 1. 프로젝트 개요
* **트랙:** A. AI Agent 트랙 (개인 생산성 향상)
* **목적:** 사용자가 제품명 또는 카테고리를 입력하면 쿠팡, 다이소, 이마트(SSG), 롯데마트(롯데온) 등 주요 구매처의 최신 가격을 조회·갱신하고, **가격(단가)·스펙/제조사·리뷰** 관점으로 멀티 에이전트 분석을 수행해 최적의 제품과 구매처를 근거와 함께 추천하는 웹 애플리케이션.
* **핵심 요구사항 (Capstone 평가 기준):**
  1. 목표에 따른 자율적 Tool 선택 (DB 조회, 웹 검색, 단가 계산)
  2. 실행 결과에 따른 분기 처리 (데이터 만료 시 자동 갱신, 모호한 입력 시 사용자 확인 질문)
  3. 최종 추천 결과와 함께 **실행 로그(근거) 및 출처 URL** 화면 표시

---

## 2. 기술 스택 및 환경
* **Language:** Python 3.11+
* **Agent Framework:** `openai-agents` (OpenAI Agents SDK)
* **LLM & Built-in Tool:** OpenAI API (`gpt-4o-mini` 또는 `gpt-4o`, 내장 `WebSearchTool` 활용)
* **Database:** SQLite3 (로컬 파일 `data/prices.db`)
* **UI:** Streamlit
* **Validation & Config:** `pydantic`, `python-dotenv`
* **환경 변수 (`.env`):**
  ```env
  OPENAI_API_KEY=sk-...
  ```

---

## 3. 시스템 아키텍처 (Manager / Orchestrator 패턴)
총괄 에이전트가 하위 전문 에이전트를 Tool(`agent.as_tool()`)로 호출하여 결과를 종합하는 구조로 설계한다.

```text
[User Input (Streamlit)]
          │
          ▼
┌─────────────────────────────────────────┐
│         Orchestrator Agent              │
│ - 입력 의도 파악 & 모호하면 1회 되묻기   │
│ - 하위 에이전트 호출 및 최종 리포트 종합 │
└───────┬───────────────┬───────────────┬─┘
        │               │               │
        ▼               ▼               ▼
┌───────────────┐ ┌───────────────┐ ┌───────────────┐
│ Price & DB    │ │ Spec & Maker  │ │ Review        │
│ Agent         │ │ Agent         │ │ Agent         │
├───────────────┤ ├───────────────┤ ├───────────────┤
│- SQLite Tools │ │- WebSearchTool│ │- WebSearchTool│
│- WebSearchTool│ │               │ │               │
│- Calc Tool    │ │               │ │               │
└───────────────┘ └───────────────┘ └───────────────┘
```

### 에이전트별 상세 역할
1. **Orchestrator Agent (총괄)**
   * 사용자 입력이 너무 광범위할 경우(예: "주방세제", "물티슈") 검색 전 핵심 기준 1가지(예: 1종/대용량 여부, 캡형/두께 선호 등)를 짧게 확인하는 **Human-in-the-loop** 분기 수행.
   * 조건이 명확하면 `Price & DB Agent` → `Spec & Maker Agent` → `Review Agent` 순으로 호출하여 후보군을 다각도로 분석.
   * 최종 결과는 **[추천 결론 / 구매처별 비교표 / 관점별 분석 요약 / 출처 URL]** 형식으로 출력.
2. **Price & DB Agent (가격 조사 및 최신화)**
   * 먼저 SQLite DB에서 해당 품목의 구매처별 가격을 조회.
   * 데이터가 없거나 `updated_at` 기준 **24시간이 경과**했으면 `WebSearchTool`로 쿠팡·다이소·이마트·롯데마트 최신 가격, 용량/수량, 상품 URL을 검색해 DB에 Upsert.
   * 반드시 `calculate_unit_price` Python Tool을 호출해 단위당 가격(100g당, 1매당, 1개당)과 배송비 포함 실구매가를 계산.
3. **Spec & Maker Agent (스펙 및 제조사 분석)**
   * 후보 상품들의 용량, 주요 성분/재질, 규격 및 **실제 제조사(특히 다이소·노브랜드 등 PB 상품의 OEM 제조사)**를 웹 검색으로 조사해 품질·신뢰도 관점 비교.
4. **Review Agent (리뷰 및 평판 분석)**
   * 블로그, 커뮤니티, 사용 후기를 웹 검색으로 수집해 각 후보 상품의 **공통 장점, 치명적 단점(예: 잘 찢어짐, 향이 강함), 가성비 체감 평가**를 요약.

---

## 4. 데이터베이스 스키마 (`data/prices.db`)

```sql
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,          -- 예: 키친타월, 주방세제, 물티슈
    store TEXT NOT NULL,             -- 쿠팡, 다이소, 이마트, 롯데마트
    product_name TEXT NOT NULL,      -- 상품명
    price INTEGER NOT NULL,          -- 판매가 (원)
    shipping_fee INTEGER DEFAULT 0,  -- 배송비 (원)
    quantity REAL NOT NULL,          -- 수치 (예: 150, 1000, 6)
    unit TEXT NOT NULL,              -- 단위 (예: 매, ml, g, 롤, 개)
    unit_price REAL,                 -- 계산된 기준 단위당 가격
    maker TEXT,                      -- 제조사 (알 수 있는 경우)
    source_url TEXT,                 -- 출처 링크
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(category, store, product_name)
);
```

* **초기 시드 데이터:** 시연 안정성을 위해 대표 생필품 3종(`키친타월`, `주방세제`, `물티슈`)의 샘플 레코드를 DB 초기화 시 선택적으로 로드할 수 있게 구성 (일부는 의도적으로 24시간 이전 날짜로 설정해 자동 최신화 동작 시연 가능).

---

## 5. Tool 명세 (`tools/`)

| 파일 | 함수명 / Tool | 설명 |
|---|---|---|
| `tools/db_tools.py` | `get_cached_prices(category: str, max_age_hours: int = 24)` | DB에서 해당 카테고리 가격 조회 및 만료 여부(`is_stale`) 반환 |
| `tools/db_tools.py` | `upsert_price_record(...)` | 검색된 최신 가격, 용량, 링크를 SQLite에 저장/갱신 |
| `tools/db_tools.py` | `list_tracked_categories()` | DB에 등록된 자주 사는 품목 목록 반환 |
| `tools/calc_tools.py` | `calculate_unit_price(price: int, shipping_fee: int, quantity: float, unit: str, base_unit_size: float = 1.0)` | 총액 및 기준 단위당 가격(예: 100ml당, 100매당, 1개당) 정확 계산 |
| Built-in | `WebSearchTool()` | OpenAI Agents SDK 내장 웹 검색 (크롤링 차단 회피) |

---

## 6. UI/UX 요구사항 (`app.py` - Streamlit)

### 사이드바 (Sidebar)
* **추적 중인 품목 가격 DB 현황:** 현재 DB에 저장된 카테고리 목록 및 마지막 업데이트 시각 표시.
* **`[선택 품목 가격 최신화]` / `[전체 가격 최신화]` 버튼:** 클릭 시 `Price & DB Agent`를 실행해 DB 가격을 최신화하고 결과 반영.
* **DB 테이블 미리보기:** 현재 저장된 `products` 테이블을 `st.dataframe`으로 확인.

### 메인 화면 (Main Area)
* **채팅 인터페이스 (`st.chat_input`, `st.chat_message`):**
  * 사용자가 제품명/카테고리 입력 → 에이전트가 필요 시 추가 질문(Human-in-the-loop) → 답변 입력 후 분석 진행.
* **에이전트 실행 근거 영역 (`st.status` 또는 `st.expander`):**
  * 어떤 에이전트와 Tool이 호출되었는지 단계별 로그 표시 (A 트랙 평가 핵심).
* **최종 추천 리포트:**
  * 최종 추천 1순위(제품명, 구매처, 추천 이유)
  * 구매처별 비교표 (가격, 배송비, 단위당 가격, 제조사, 핵심 장단점)
  * 참고 출처 URL 목록

---

## 7. 권장 폴더 구조

```text
smart-mart-agent/
├── .env                    # OPENAI_API_KEY
├── requirements.txt        # openai-agents, streamlit, pydantic, python-dotenv
├── specsheet.md            # 본 명세서
├── app.py                  # Streamlit 메인 UI
├── data/
│   └── prices.db           # SQLite DB (자동 생성)
├── db/
│   └── database.py         # SQLite 연결, 테이블 생성, 시드 데이터
├── tools/
│   ├── db_tools.py         # @function_tool (DB 조회/갱신)
│   └── calc_tools.py       # @function_tool (단위 가격/배송비 계산)
└── agents_core/
    ├── sub_agents.py       # Price, Spec/Maker, Review 에이전트 정의
    └── orchestrator.py     # Orchestrator 에이전트 및 실행 래퍼
```

---

## 8. 구현 시 주의사항 (Constraints)
1. **직접 크롤링 금지:** Playwright, Selenium, BeautifulSoup으로 쿠팡/이마트/롯데마트/다이소 페이지를 직접 스크래핑하지 않는다. 모든 외부 정보 조회는 `WebSearchTool`을 사용한다.
2. **계산은 반드시 Python Tool 사용:** LLM이 암산으로 단위 가격을 계산하지 않도록 프롬프트에 `calculate_unit_price` 호출을 강제한다.
3. **결측치 예외 처리:** 특정 구매처(예: 다이소)에 정확히 일치하는 상품이 없을 경우 억지로 지어내지 말고 "해당 구매처 취급 정보 없음"으로 명시한다.
4. **비동기 처리:** `openai-agents`의 `Runner.run`은 비동기(`asyncio`) 기반이므로 Streamlit 환경에서 이벤트 루프 충돌이 나지 않도록 안전하게 래핑한다.

---

## 9. Claude Code 단계별 구현 계획
1. **Phase 1 (기반 구축):** 폴더 구조 생성, `requirements.txt` 작성, `db/database.py` 및 `tools/db_tools.py`, `tools/calc_tools.py` 구현 및 단위 테스트.
2. **Phase 2 (멀티 에이전트 구현):** `agents_core/sub_agents.py` 및 `agents_core/orchestrator.py` 구현, CLI에서 단일 품목(예: "키친타월")으로 End-to-End 동작 및 Tool 호출 로그 확인.
3. **Phase 3 (Streamlit UI 연동):** `app.py` 구현 (채팅 루프, Human-in-the-loop 대화 상태 유지, 사이드바 가격 DB 조회 및 일괄 최신화 버튼, 실행 로그 표시).
4. **Phase 4 (시연 폴리싱):** 대표 3개 품목(키친타월, 주방세제, 물티슈) 시연 테스트, 출력 마크다운 표 가독성 개선 및 에러 핸들링 보강.