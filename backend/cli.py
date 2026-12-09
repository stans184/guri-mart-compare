"""CLI로 에이전트를 End-to-End 실행해 보는 스크립트 (프론트 없이 확인용).

    python backend/cli.py "주방세제 대용량 리필 추천해줘"
    python backend/cli.py --seed "물티슈"      # 샘플 데이터 로드 후 실행

확인 질문이 오면 터미널에서 답을 입력하면 같은 세션으로 이어진다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid

from agents_core.orchestrator import SESSIONS, chat
from db.database import init_db


async def _run_turn(session_id: str, message: str) -> dict:
    task = asyncio.create_task(chat(session_id, message))
    printed = 0
    while not task.done():
        await asyncio.sleep(0.5)
        state = SESSIONS.get(session_id)
        if state and state.logger:
            for ev in state.logger.snapshot(printed):
                print(ev.as_line() + (f"\n           └ {ev.detail}" if ev.detail else ""), flush=True)
                printed += 1
    return task.result()


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("message")
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--json", action="store_true", help="최종 응답 JSON 전체 출력")
    args = parser.parse_args()

    init_db(seed=args.seed)
    session_id = f"cli-{uuid.uuid4().hex[:8]}"
    message = args.message
    while True:
        payload = await _run_turn(session_id, message)
        print("\n" + "=" * 70)
        print(f"status={payload['status']}  tokens={payload['total_tokens']}  "
              f"elapsed={payload['elapsed_seconds']}s")
        print(payload["reply"])
        if payload["status"] == "needs_clarification":
            print("선택지:", " / ".join(payload["clarification_options"]))
            message = input("답변> ").strip() or "상관없음"
            continue
        break

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("\n[비교]")
        for c in payload["comparisons"]:
            print(f"- {c['store']}: {c['product_name'] or c['availability']} | {c['price']} | "
                  f"{c['unit_price_text']} | {c['maker']} | {c['data_origin']}")
        print(f"\n[출처 {len(payload['sources'])}개]")
        for s in payload["sources"][:10]:
            print(f"- {s['title']}: {s['url']}")


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
