import asyncio

import pytest
from telegram.error import BadRequest, TimedOut

from ph4monitlib.tbot import TelegramBot, split_message


class FakeBot:
    def __init__(self, errors=()):
        self.errors = list(errors)
        self.sent = []

    async def send_message(self, chat_id, text):
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append(text)
        return text


def send(bot, text):
    tbot = TelegramBot()
    tbot.send_retry_delay = 0
    return asyncio.run(tbot._send_text(bot, 1, text))


@pytest.mark.parametrize("text", ["", "short", "x" * 9000, "line\n" * 2000, "\n" + "x" * 5000])
def test_split_message(text):
    parts = split_message(text)
    assert "".join(parts) == text
    assert all(len(x) <= 4000 for x in parts)


def test_long_message_is_sent_in_parts():
    bot = FakeBot()
    send(bot, "line\n" * 2000)
    assert len(bot.sent) == 3


def test_network_error_is_retried():
    bot = FakeBot([TimedOut(), TimedOut()])
    assert send(bot, "hi") == "hi"
    assert bot.sent == ["hi"]


def test_send_gives_up_after_three_attempts():
    with pytest.raises(TimedOut):
        send(FakeBot([TimedOut()] * 3), "hi")


def test_bad_request_is_not_retried():
    bot = FakeBot([BadRequest("chat not found")])
    with pytest.raises(BadRequest):
        send(bot, "hi")
    assert bot.sent == []
