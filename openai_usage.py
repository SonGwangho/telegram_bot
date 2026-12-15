"""이 봇이 받은 Responses API 사용량만 일별로 합산한다. 대화 내용과 사용자 ID는 저장하지 않는다."""

from __future__ import annotations

import calendar
import logging
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import storage
from appointment import seoul_today
from config import openai_billing_day, openai_monthly_credit_usd


logger = logging.getLogger(__name__)
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS daily (
        day TEXT PRIMARY KEY, calls INTEGER, inputs INTEGER, cached INTEGER,
        outputs INTEGER, searches INTEGER, cost_nano INTEGER, unpriced INTEGER
    )
"""


def _connect() -> sqlite3.Connection:
    storage.DATA_DIR.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(storage.DATA_DIR / "openai_usage.sqlite3", timeout=5)


def record_usage(payload: dict[str, Any], model: str) -> None:
    """응답을 재생성하지 않도록 집계 실패는 별도로 로그에 남긴다."""
    try:
        usage = payload.get("usage") or {}
        inputs = int(usage.get("input_tokens", 0))
        cached = int((usage.get("input_tokens_details") or {}).get("cached_tokens", 0))
        outputs = int(usage.get("output_tokens", 0))
        searches = sum(
            item.get("type") == "web_search_call"
            and (item.get("action") or {}).get("type", "search") == "search"
            for item in payload.get("output") or []
        )
        # https://developers.openai.com/api/docs/pricing — 단위는 10억분의 1달러.
        name = payload.get("model") or model
        priced = (
            (name == "gpt-5.4-mini" or name.startswith("gpt-5.4-mini-"))
            and "input_tokens" in usage and "output_tokens" in usage
            and 0 <= cached <= inputs and outputs >= 0
        )
        cost = (inputs - cached) * 750 + cached * 75 + outputs * 4500 if priced else 0
        cost += searches * 10_000_000
        with closing(_connect()) as db, db:
            db.execute(_SCHEMA)
            db.execute(
                """INSERT INTO daily VALUES (?, 1, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(day) DO UPDATE SET
                     calls=calls+1, inputs=inputs+excluded.inputs, cached=cached+excluded.cached,
                     outputs=outputs+excluded.outputs, searches=searches+excluded.searches,
                     cost_nano=cost_nano+excluded.cost_nano, unpriced=unpriced+excluded.unpriced""",
                (seoul_today().isoformat(), inputs, cached, outputs, searches, cost, int(not priced)),
            )
    except (OSError, sqlite3.Error, AttributeError, TypeError, ValueError, OverflowError) as error:
        logger.warning("OpenAI usage recording failed: %s", type(error).__name__)


def _period_start(today: date, day: int) -> date:
    def renewal(month: date) -> date:
        return month.replace(day=min(day, calendar.monthrange(month.year, month.month)[1]))

    start = renewal(today)
    if start > today:
        start = renewal(today.replace(day=1) - timedelta(days=1))
    return start


def usage_report() -> str:
    try:
        day = int(openai_billing_day)
        budget = Decimal(openai_monthly_credit_usd)
        if not (1 <= day <= 31 and budget.is_finite() and 0 <= budget <= 1_000_000):
            raise ValueError
    except (ValueError, InvalidOperation):
        return "OPENAI_BILLING_DAY(1~31)와 OPENAI_MONTHLY_CREDIT_USD 설정을 확인해 주세요."

    today = seoul_today()
    start = _period_start(today, day)
    with closing(_connect()) as db, db:
        db.execute(_SCHEMA)
        row = db.execute(
            """SELECT SUM(calls), SUM(inputs), SUM(cached), SUM(outputs), SUM(searches),
                      SUM(cost_nano), SUM(unpriced)
               FROM daily WHERE day BETWEEN ? AND ?""",
            (start.isoformat(), today.isoformat()),
        ).fetchone()
    calls, inputs, cached, outputs, searches, cost, unpriced = (value or 0 for value in row)
    spent = Decimal(cost) / 1_000_000_000
    lines = [
        f"이 봇의 OpenAI 사용량 · {start} ~ {today} (한국 시간)",
        f"응답 {calls:,}회 · 웹 검색 {searches:,}회",
        f"입력 {inputs:,}토큰 (캐시 {cached:,}) · 출력 {outputs:,}토큰",
    ]
    if unpriced:
        lines.append(f"단가 또는 토큰 정보가 없는 응답 {unpriced:,}건이 있어 잔액 추정이 어렵습니다.")
    else:
        lines.extend([
            f"예상 사용액 ${spent:,.4f} / ${budget:,.2f}",
            f"예상 잔액 ${max(0, budget - spent):,.4f}",
        ])
    lines.append("봇 집계 시작 전 사용량과 다른 앱의 비용은 제외한 추정치입니다.")
    lines.append("실제 잔액 확인 https://platform.openai.com/settings/organization/billing/overview")
    return "\n".join(lines)
