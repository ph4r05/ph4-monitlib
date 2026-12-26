import asyncio
from types import SimpleNamespace

import pytest
from telegram.error import BadRequest, InvalidToken, TimedOut

from ph4monitlib.mute import Mute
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


def start_bot(errors, disabled=False):
    """Runs start_with_retry with a start that raises the given errors in turn, then succeeds."""
    tbot = TelegramBot(disabled=disabled)
    tbot.start_retry_delay = 0.01
    calls = []

    async def start():
        calls.append(tbot.disabled)
        if errors:
            raise errors.pop(0)

    async def main():
        await tbot.start_with_retry(start)
        if tbot.start_retry_task:
            assert tbot.disabled  # no sending with a bot that is not running
            await asyncio.wait_for(tbot.start_retry_task, timeout=5)

    asyncio.run(main())
    return tbot, calls


def test_start_is_retried_after_network_error():
    tbot, calls = start_bot([TimedOut(), TimedOut()])
    assert calls == [False, False, False]
    assert not tbot.disabled


def test_invalid_token_is_not_retried():
    tbot, calls = start_bot([InvalidToken()])
    assert len(calls) == 1
    assert tbot.disabled


def test_disabled_bot_is_not_started():
    tbot, calls = start_bot([], disabled=True)
    assert calls == []
    assert tbot.disabled


def test_help_commands_are_not_duplicated():
    tbot = TelegramBot()
    count = len(tbot.help_commands)
    tbot.add_help_commands(["/a - a"])
    tbot.add_help_commands(["/a - a", "/b - b"])
    assert tbot.help_commands[count:] == ["/a - a", "/b - b"]


@pytest.mark.parametrize("args, muted", [(["10m"], True), ([], False), (["10"], False), (["x"], False)])
def test_cmd_mute(args, muted):
    bot = FakeBot()
    mute = Mute()
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=1))
    hlp = TelegramBot().handler_helper("mute_tel", update, SimpleNamespace(bot=bot, args=args))
    asyncio.run(hlp.cmd_mute(mute, "telegram notifications"))
    assert mute.is_muted() == muted
    assert bot.sent[0].startswith("OK: " if muted else "Usage: /mute_tel")
