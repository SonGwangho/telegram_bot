import asyncio
import logging
from datetime import date, datetime, timedelta

from telegram import Bot

import fitness
from appointment import SEOUL_TIMEZONE


logger = logging.getLogger(__name__)
REPORT_HOUR = 8
SHARED_AUTHOR = "모두"


def next_report_time(now: datetime) -> datetime:
    local_now = now.astimezone(SEOUL_TIMEZONE)
    report_time = local_now.replace(hour=REPORT_HOUR, minute=0, second=0, microsecond=0)
    return report_time if local_now <= report_time else report_time + timedelta(days=1)


async def send_daily_report(bot: Bot, chat_id: int | str, day: date) -> None:
    try:
        week = await asyncio.to_thread(fitness.fetch_weekly_schedule)
    except fitness.FitnessScheduleError as error:
        logger.error("오늘 일정 조회 실패 (%s)", error)
        return

    day_text = day.isoformat()
    schedule = next((schedule for schedule in week.days if schedule.date == day_text), None)
    if schedule is None:
        return

    memos_by_author: dict[str, list[str]] = {}
    for memo in schedule.memos:
        memos_by_author.setdefault(memo.author or SHARED_AUTHOR, []).append(memo.body)
    shared_memos = memos_by_author.pop(SHARED_AUTHOR, [])
    if not memos_by_author:
        return

    sections = [f"{day_text} 오늘 일정 ({len(memos_by_author)}명)"]
    if schedule.is_unavailable:
        sections.append("참석 불가")
    elif schedule.is_available:
        sections.append("참석 가능")
    sections.extend("\n".join((author, *memos)) for author, memos in memos_by_author.items())
    if shared_memos:
        sections.append("\n".join((SHARED_AUTHOR, *shared_memos)))
    await fitness.send_plain_message(bot, chat_id, "\n\n".join(sections))


async def run_daily_report(bot: Bot, chat_id: int | str) -> None:
    due = next_report_time(datetime.now(SEOUL_TIMEZONE))
    while True:
        now = datetime.now(SEOUL_TIMEZONE)
        if now < due:
            await asyncio.sleep(min((due - now).total_seconds(), 60))
            continue
        if now.date() == due.date():
            try:
                await send_daily_report(bot, chat_id, due.date())
            except Exception as error:
                logger.error("오늘 일정 알림 처리 실패 (%s)", type(error).__name__)
        after_due = due + timedelta(microseconds=1)
        due = next_report_time(max(datetime.now(SEOUL_TIMEZONE), after_due))
