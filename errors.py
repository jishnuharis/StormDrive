"""Plain-language messages for failures. The technical detail goes to the log."""

from __future__ import annotations

from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter


def friendly(exc: BaseException) -> str:
    if isinstance(exc, RetryAfter):
        return "Telegram is busy. Wait a minute and try again."
    if isinstance(exc, Forbidden):
        return "Telegram did not allow that. Check the bot is still an admin of the archive group."
    if isinstance(exc, BadRequest):  # a subclass of NetworkError, so it is checked first
        return "Telegram refused the request."
    if isinstance(exc, NetworkError):
        return "Telegram could not be reached. Try again in a minute."
    if isinstance(exc, ValueError):
        return "The file is not in a form StormDrive can read."
    return "Something went wrong. The server log has the details."
