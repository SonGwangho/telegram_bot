import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date

import requests
from telegram import Bot
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

import storage
from chat_history import split_chat_summary


SCHEDULE_URL = "https://gwangho.vercel.app/api/fitness/schedules/latest"
WEEKLY_SCHEDULE_URL = "https://gwangho.vercel.app/api/fitness/schedules/weekly"
logger = logging.getLogger(__name__)
_sending_schedule = ContextVar("sending_schedule", default=False)


def _allow_transport_log(_record: logging.LogRecord) -> bool:
    return not _sending_schedule.get()


# PTB logs payloads at DEBUG and HTTPX logs bot-token-bearing URLs at INFO.
for _logger_name in ("telegram.Bot", "telegram.ext.ExtBot", "httpx"):
    logging.getLogger(_logger_name).addFilter(_allow_transport_log)


class FitnessScheduleError(RuntimeError):
    pass


@dataclass(frozen=True)
class FitnessMemo:
    body: str
    author: str


@dataclass(frozen=True)
class FitnessSchedule:
    date: str
    memos: tuple[FitnessMemo, ...]
    is_available: bool = False
    is_unavailable: bool = False
    day_of_week: str = ""


@dataclass(frozen=True)
class WeeklyFitnessSchedule:
    start: str
    end: str
    days: tuple[FitnessSchedule, ...]


def load_registered_users() -> dict[str, dict]:
    try:
        users = storage.get("user")
    except FileNotFoundError:
        return {}
    if not isinstance(users, dict):
        raise ValueError("User registry must be an object.")
    return {
        telegram_id: user
        for telegram_id, user in users.items()
        if isinstance(telegram_id, str)
        and re.fullmatch(r"[1-9][0-9]{0,15}", telegram_id)
        and isinstance(user, dict)
        and all(
            isinstance(user.get(field), str) and user[field].strip()
            for field in ("name", "birthdate")
        )
    }


def find_registered_user(telegram_id: str) -> dict | None:
    return load_registered_users().get(telegram_id)


def _schedule_date(value: object) -> str:
    if isinstance(value, str):
        try:
            if date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    raise FitnessScheduleError("Invalid schedule date.")


def _parse_memos(value: object) -> tuple[FitnessMemo, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise FitnessScheduleError("Invalid schedule memos.")
    memos = []
    for memo in value:
        if not isinstance(memo, dict):
            continue
        body = memo.get("body")
        if not isinstance(body, str) or not body.strip():
            continue
        author = memo.get("author")
        memos.append(FitnessMemo(body.strip(), author.strip() if isinstance(author, str) else ""))
    return tuple(memos)


def _parse_day(schedule: object) -> FitnessSchedule:
    if not isinstance(schedule, dict):
        raise FitnessScheduleError("Invalid schedule.")
    day_of_week = schedule.get("dayOfWeek")
    return FitnessSchedule(
        date=_schedule_date(schedule.get("date")),
        memos=_parse_memos(schedule.get("memos")),
        is_available=schedule.get("isAvailable") is True,
        is_unavailable=schedule.get("isUnavailable") is True,
        day_of_week=day_of_week.strip() if isinstance(day_of_week, str) else "",
    )


def _fetch_schedule_payload(url: str, **options) -> object:
    try:
        with requests.get(url, timeout=(3, 5), allow_redirects=False, **options) as response:
            if response.status_code != 200:
                raise FitnessScheduleError("Fitness API returned an unexpected status.")
            return response.json()
    except (requests.RequestException, ValueError) as error:
        raise FitnessScheduleError(type(error).__name__) from None


def fetch_latest_schedule(telegram_id: str) -> FitnessSchedule | None:
    payload = _fetch_schedule_payload(SCHEDULE_URL, params={"telegramId": telegram_id})
    if not isinstance(payload, dict) or "schedule" not in payload:
        raise FitnessScheduleError("Missing schedule.")
    schedule = payload["schedule"]
    return _parse_day(schedule) if schedule is not None else None


def fetch_weekly_schedule() -> WeeklyFitnessSchedule:
    payload = _fetch_schedule_payload(WEEKLY_SCHEDULE_URL)
    if not isinstance(payload, dict) or not isinstance(raw_days := payload.get("schedules"), list):
        raise FitnessScheduleError("Missing weekly schedules.")
    start = _schedule_date(payload.get("weekStart"))
    end = _schedule_date(payload.get("weekEnd"))
    days = tuple(sorted((_parse_day(day) for day in raw_days), key=lambda day: day.date))
    if start > end or any(not start <= day.date <= end for day in days):
        raise FitnessScheduleError("Invalid weekly schedule range.")
    return WeeklyFitnessSchedule(start, end, days)


def format_schedule_details(schedule: FitnessSchedule, *, show_authors: bool = False) -> str:
    details = []
    if schedule.is_unavailable:
        details.append("참석 불가")
    elif schedule.is_available:
        details.append("참석 가능")
    if schedule.memos:
        details.extend(
            f"{memo.author} · {memo.body}" if show_authors and memo.author else memo.body
            for memo in schedule.memos
        )
    else:
        details.append("메모 없음")
    return "\n".join(details)


def format_schedule(schedule: FitnessSchedule) -> str:
    return f"{schedule.date} 일정\n\n{format_schedule_details(schedule)}"


def format_personal_schedule(name: str, schedule: FitnessSchedule) -> str:
    body = "\n\n".join(memo.body for memo in schedule.memos) or "메모 없음"
    return f"{name}님의 {schedule.date[5:]} 일정\n\n{body}"


def format_weekly_schedule(week: WeeklyFitnessSchedule) -> str:
    title = f"이번 주 일정 ({week.start[5:]} ~ {week.end[5:]})"
    days = []
    for day in week.days:
        if not (day.memos or day.is_available or day.is_unavailable):
            continue
        heading = f"{day.date[5:]} {day.day_of_week}".rstrip()
        days.append(f"{heading}\n{format_schedule_details(day, show_authors=True)}")
    if not days:
        days.append("등록된 일정이 없습니다.")
    return "\n\n".join((title, *days))


async def send_plain_message(bot: Bot, chat_id: int | str, text: str) -> str:
    sent_parts = 0
    log_context = _sending_schedule.set(True)
    try:
        for part in split_chat_summary(text):
            await bot.send_message(
                chat_id=chat_id,
                text=part,
                parse_mode=None,
                disable_web_page_preview=True,
                connect_timeout=5,
                read_timeout=10,
                write_timeout=10,
                pool_timeout=5,
            )
            sent_parts += 1
    except (BadRequest, Forbidden, RetryAfter) as error:
        logger.warning("일정 메시지 발송 거절 (%s)", type(error).__name__)
        return "partially_sent" if sent_parts else "send_failed"
    except TelegramError as error:
        logger.warning("일정 메시지 발송 결과 미확인 (%s)", type(error).__name__)
        return "delivery_unknown"
    finally:
        _sending_schedule.reset(log_context)
    return "sent"
