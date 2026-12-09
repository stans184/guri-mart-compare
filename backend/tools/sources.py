"""설정된 데이터 소스만 Price & DB Agent의 도구로 켜고, 프롬프트에 넣을 설명을 만든다."""

from __future__ import annotations

from agents import Tool

from tools.coupang_source import coupang_partners_configured, search_coupang_partners
from tools.mcp_connectors import mcp_price_tools
from tools.public_mart_apis import public_api_status, search_champrice, search_kamis, search_local_price


def active_source_tools() -> tuple[list[Tool], list[str]]:
    tools: list[Tool] = []
    lines: list[str] = []
    if coupang_partners_configured():
        tools.append(search_coupang_partners)
        lines.append("`search_coupang_partners(keyword)`: 쿠팡 상품명·판매가·무료배송 (쿠팡 파트너스 API, 시간당 9회 한도) → save_offer")
    status = public_api_status()
    if status["champrice"]:
        tools.append(search_champrice)
        lines.append("`search_champrice(keyword)`: 한국소비자원 참가격 — 대형마트 오프라인 조사가·할인·1+1 (약 2주 간격 조사) "
                     "→ 이마트/롯데마트 상품은 save_offer, 그 밖의 판매점은 참고 시세")
    if status["kamis"]:
        tools.append(search_kamis)
        lines.append("`search_kamis(keyword)`: KAMIS 농축수산물 일별 소매 시세 (채소·과일·계란·육류). 참고 시세라 저장하지 않는다")
    if status["local_price"]:
        tools.append(search_local_price)
        lines.append("`search_local_price(keyword)`: 서울시 생필품·농수축산물 조사가(이마트/롯데마트 지점은 save_offer) / "
                     "경기도 품목별 물가지수(추세 참고)")
    for tool, line in mcp_price_tools():
        tools.append(tool)
        lines.append(line)
    return tools, lines
