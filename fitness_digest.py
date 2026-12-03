import asyncio
import logging
from datetime import date, datetime, timedelta

from telegram import Bot

import fitness
from appointment import SEOUL_TIMEZONE


logger = logging.getLogger(__name__)
REPORT_HOUR = 8
MAX_CONCURRENT_LOOKUPS = 4


def next_report_time(now: datetime) -> datetime:
    local_now = now.astimezone(SEOUL_TIMEZONE)
    report_time = local_now.replace(hour=REPORT_HOUR, minute=0, second=0, microsecond=0)
    return report_time if local_now <= report_time else report_time + timedelta(days=1)


async def send_daily_report(bot: Bot, chat_id: int | str, day: date) -> None:
    try:
        users = await asyncio.to_thread(fitness.load_registered_users)
    except (OSError, ValueError) as error:
        logger.error("오늘 일정 사용자 목록 조회 실패 (%s)", type(error).__name__)
        await fitness.send_plain_message(
            bot, chat_id, f"{day} 오늘 일정\n\n사용자 목록을 조회하지 못했습니다."
        )
        return

    limit = asyncio.Semaphore(MAX_CONCURRENT_LOOKUPS)

    async def lookup(telegram_id: str) -> fitness.FitnessSchedule | None:
        async with limit:
            return await asyncio.to_thread(fitness.fetch_latest_schedule, telegram_id)

    schedules = await asyncio.gather(*(lookup(telegram_id) for telegram_id in users), return_exceptions=True)
    day_text = day.isoformat()
    entries = []
    failed = 0
    for user, schedule in zip(users.values(), schedules):
        if isinstance(schedule, BaseException):
            failed += 1
        elif schedule is not None and schedule.date == day_text:
            entries.append(f"{user['name'].strip()}\n{fitness.format_schedule_details(schedule)}")

    if not entries and not failed:
        return
    sections = [f"{day_text} 오늘 일정 ({len(entries)}명)", *entries]
    if failed:
        logger.warning("오늘 일정 조회 실패 (%d명)", failed)
        sections.append(f"일정을 조회하지 못한 사용자 {failed}명")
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
