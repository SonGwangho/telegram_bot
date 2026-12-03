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
class FitnessSchedule:
    date: str
    memos: tuple[str, ...]
    is_available: bool = False
    is_unavailable: bool = False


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


def _parse_schedule(payload: object) -> FitnessSchedule | None:
    if not isinstance(payload, dict) or "schedule" not in payload:
        raise ValueError("Missing schedule.")
    schedule = payload["schedule"]
    if schedule is None:
        return None
    if not isinstance(schedule, dict):
        raise ValueError("Invalid schedule.")
    day = schedule.get("date")
    memos = schedule.get("memos")
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("Invalid schedule date.")
    if memos is not None and not isinstance(memos, list):
        raise ValueError("Invalid schedule memos.")
    bodies = tuple(
        memo["body"].strip()
        for memo in memos or ()
        if isinstance(memo, dict)
        and isinstance(memo.get("body"), str)
        and memo["body"].strip()
    )
    return FitnessSchedule(
        day, bodies,
        is_available=schedule.get("isAvailable") is True,
        is_unavailable=schedule.get("isUnavailable") is True,
    )


def fetch_latest_schedule(telegram_id: str) -> FitnessSchedule | None:
    try:
        with requests.get(
            SCHEDULE_URL,
            params={"telegramId": telegram_id},
            timeout=(3, 5),
            allow_redirects=False,
        ) as response:
            if response.status_code != 200:
                raise FitnessScheduleError("Fitness API returned an unexpected status.")
            return _parse_schedule(response.json())
    except (requests.RequestException, ValueError) as error:
        raise FitnessScheduleError(type(error).__name__) from None


def format_schedule_details(schedule: FitnessSchedule) -> str:
    details = []
    if schedule.is_unavailable:
        details.append("참석 불가")
    elif schedule.is_available:
        details.append("참석 가능")
    details.extend(schedule.memos or ("메모 없음",))
    return "\n".join(details)


def format_schedule(schedule: FitnessSchedule) -> str:
    return f"{schedule.date} 일정\n\n{format_schedule_details(schedule)}"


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
