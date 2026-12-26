#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import asyncio
import logging
import threading
from typing import List, Optional

from telegram import Update, User
from telegram.error import BadRequest, InvalidToken, NetworkError, TelegramError
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from ph4monitlib import call_not_none, coalesce, defvalkey
from ph4monitlib.mute import Mute

logger = logging.getLogger(__name__)

# Telegram rejects messages over 4096 characters
MAX_MESSAGE_LEN = 4000


def split_message(text: str, limit: int = MAX_MESSAGE_LEN) -> List[str]:
    """Splits text to parts Telegram accepts, preferably at line ends."""
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 1, limit) + 1 or limit
        parts.append(text[:cut])
        text = text[cut:]
    return parts + [text]


class TelegramBot:
    def __init__(
        self,
        api_key=None,
        /,
        disabled=False,
        timeout=None,
        polling_args=None,
        connect_timeout=None,
        read_timeout=None,
        write_timeout=None,
        poll_timeout=None,
    ):
        self.bot_app = None
        self.bot_thread = None
        self.disabled = disabled
        self.timeout = timeout
        self.polling_args = polling_args
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.write_timeout = write_timeout
        self.poll_timeout = poll_timeout

        self.bot_apikey = api_key
        self.allowed_usernames = []
        self.allowed_userids = []
        self.registered_chat_ids = []
        self.registered_chat_ids_set = set()
        self.send_attempts = 3
        self.send_retry_delay = 2
        self.start_retry_delay = 10
        self.start_retry_delay_max = 5 * 60
        self.start_retry_task = None
        self.start_error = None
        self.start_finished = False
        self.help_commands = [
            "/start - register",
            "/stop - deregister",
            "/help - this list",
        ]

    def init_bot(self):
        builder = ApplicationBuilder().token(self.bot_apikey)
        call_not_none(builder.connect_timeout, coalesce(self.connect_timeout, self.timeout))
        call_not_none(builder.read_timeout, coalesce(self.read_timeout, self.timeout))
        call_not_none(builder.write_timeout, coalesce(self.write_timeout, self.timeout))
        call_not_none(builder.pool_timeout, coalesce(self.poll_timeout, self.timeout))
        self.bot_app = builder.build()

        help_handler = CommandHandler("help", self.bot_cmd_help)
        start_handler = CommandHandler("start", self.bot_cmd_start)
        stop_handler = CommandHandler("stop", self.bot_cmd_stop)

        self.bot_app.add_handler(help_handler)
        self.bot_app.add_handler(start_handler)
        self.bot_app.add_handler(stop_handler)

    def add_handler(self, handler):
        self.bot_app.add_handler(handler)

    def add_handlers(self, handlers):
        self.bot_app.add_handlers(handlers)

    def add_help_commands(self, commands):
        """Adds lines to the /help text, can be called repeatedly."""
        self.help_commands += [x for x in commands if x not in self.help_commands]

    def get_polling_args(self):
        args = self.polling_args or {}
        if self.timeout:
            args["timeout"] = self.timeout
        return args

    def load_bot_thread(self):
        """Running bot in a separate thread. Experimental method.
        Message handling does not work"""
        if not self.bot_apikey:
            logger.info("Telegram bot API key not configured")
            return

        self.init_bot()

        def looper(cloop):
            logger.debug("Starting looper for loop %s" % (cloop,))
            asyncio.set_event_loop(cloop)
            cloop.run_forever()

        worker_loop = asyncio.new_event_loop()
        worker_thread = threading.Thread(target=looper, args=(worker_loop,))
        worker_thread.daemon = True
        worker_thread.start()

        logger.info("Starting bot thread")

        # async def main_coro():
        #     logger.info('Main bot coroutine started')
        #     await self.bot_app.updater.start_polling()
        #     logger.info('Main bot coroutine finished')

        # r = asyncio.run_coroutine_threadsafe(main_coro(), worker_loop)
        # logger.info(f'Bot coroutine submitted {r}')
        loop = asyncio.new_event_loop()

        def error_callback(exc: TelegramError) -> None:
            logger.info(f"Error callback {exc}")
            self.bot_app.create_task(self.bot_app.process_error(error=exc, update=None))

        # This method does not support message handling for some reason
        def bot_internal():
            logger.info("Starting bot thread")
            asyncio.set_event_loop(loop)

            loop.run_until_complete(self.bot_app.initialize())
            if self.bot_app.post_init:
                loop.run_until_complete(self.bot_app.post_init(self.bot_app))
            loop.run_until_complete(
                self.bot_app.updater.start_polling(error_callback=error_callback, **self.get_polling_args())
            )  # one of updater.start_webhook/polling

            logger.info("Bot app start")
            loop.run_until_complete(self.bot_app.start())
            logger.info("Bot running forever")
            loop.run_forever()
            logger.info("Stopping bot thread")

        self.bot_thread = threading.Thread(target=bot_internal, args=())
        self.bot_thread.daemon = False
        self.bot_thread.start()

        if False:
            self.bot_app.run_polling()

    async def start_bot_async(self):
        if not self.bot_apikey:
            logger.warning("Telegram bot API key not configured")
            return
        if self.disabled:
            logger.info("Telegram bot disabled")
            return

        def error_callback(exc: TelegramError) -> None:
            logger.info(f"Error callback {exc}")
            self.bot_app.create_task(self.bot_app.process_error(error=exc, update=None))

        try:
            if not self.bot_app:
                self.init_bot()
            # Has to be the last handler. Private chats only, not to answer other people and bots in groups.
            self.bot_app.add_handler(
                MessageHandler(filters.TEXT & filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE, self.bot_unknown)
            )
            await self.bot_app.initialize()
            if self.bot_app.post_init:
                await self.bot_app.post_init(self.bot_app)
            await self.bot_app.updater.start_polling(error_callback=error_callback, **self.get_polling_args())

            logger.info("Bot app start")
            await self.bot_app.start()
            logger.info("Bot started")
            self.start_finished = True

        except Exception as e:
            logger.error(f"Error starting telegram bot {e}", exc_info=e)
            self.start_error = e
            raise

    async def start_with_retry(self, start_fnc=None):
        """Starts the bot. If it fails, e.g., the network is not up yet, keeps trying in the background.
        start_fnc has to create a new bot_app with init_bot() on each call. Notifications are dropped meanwhile."""
        if self.disabled:
            logger.info("Telegram bot disabled")
            return
        if not await self._try_start(start_fnc):
            self.start_retry_task = asyncio.create_task(self._retry_start(start_fnc))

    async def _try_start(self, start_fnc=None) -> bool:
        """Returns False if the start failed and is worth retrying."""
        try:
            self.disabled = False
            if start_fnc:
                await start_fnc()
            else:
                self.init_bot()
                await self.start_bot_async()
            return True
        except Exception as e:
            logger.error(f"Could not start telegram bot: {e}")
            await self._shutdown_bot()
            self.disabled = True
            return isinstance(e, InvalidToken)

    async def _retry_start(self, start_fnc=None):
        delay = self.start_retry_delay
        while True:
            await asyncio.sleep(delay)
            logger.info("Retrying telegram bot start")
            if await self._try_start(start_fnc):
                return
            delay = min(delay * 2, self.start_retry_delay_max)

    async def stop_bot_async(self):
        if self.start_retry_task:
            self.start_retry_task.cancel()
        if self.disabled:
            logger.info("Telegram bot disabled")
            return
        await self._shutdown_bot()

    async def _shutdown_bot(self):
        if not self.bot_app:
            return

        # We arrive here either by catching the exceptions above or if the loop gets stopped
        logger.info("Stopping telegram bot")
        try:
            # Mypy doesn't know that we already check if updater is None
            if self.bot_app.updater.running:  # type: ignore[union-attr]
                await self.bot_app.updater.stop()  # type: ignore[union-attr]
            if self.bot_app.running:
                await self.bot_app.stop()
            await self.bot_app.shutdown()
            if self.bot_app.post_shutdown:
                await self.bot_app.post_shutdown(self.bot_app)

        except Exception as e:
            logger.warning(f"Exception in closing the bot {e}", exc_info=e)

    def is_user_allowed(self, user: Optional[User]):
        if not user:
            return False

        if user.id in self.allowed_userids:
            return True

        if user.username in self.allowed_usernames:
            return True
        return False

    async def reject_user(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat is None:
            return
        await context.bot.send_message(chat_id=update.effective_chat.id, text="Fuck off")

    async def check_user(self, method, update: Update, context: ContextTypes.DEFAULT_TYPE):
        message = update.effective_message  # edited messages too
        if message is None:
            logger.error("message")
            return False
        if update.effective_chat is None:
            logger.error("effective chat is None")
            return False

        user_allowed = self.is_user_allowed(message.from_user)
        logger.info(
            f'New "{method}" message with chat_id: {update.effective_chat.id}, from {message.from_user}'
            f", allowed {user_allowed}"
        )
        if not user_allowed:
            await self.reject_user(update, context)
            return False
        return True

    async def bot_cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not await self.check_user("help", update, context):
            return
        await self.reply_msg("Help: \n" + "\n".join(self.help_commands), update, context)

    async def bot_unknown(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Unknown command or a plain text"""
        if not self.is_user_allowed(update.effective_user):
            return
        logger.info("Unknown command received")
        await self.reply_msg("Unknown command. Help: \n" + "\n".join(self.help_commands), update, context)

    async def bot_cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not await self.check_user("start", update, context):
            return
        if not update.effective_chat:
            return

        await context.bot.send_message(chat_id=update.effective_chat.id, text="Registered")
        self.registered_chat_ids_set.add(update.effective_chat.id)

    async def bot_cmd_stop(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not await self.check_user("stop", update, context):
            return
        if not update.effective_chat:
            return

        await context.bot.send_message(chat_id=update.effective_chat.id, text="Deregistering you")
        self.registered_chat_ids_set.discard(update.effective_chat.id)

    async def reply_msg(self, text, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_chat:
            return
        await self._send_text(context.bot, update.effective_chat.id, text)

    async def _send_text(self, bot, chat_id, text, **kwargs):
        """Sends text in parts if it is too long, retries network errors. Returns the last message."""
        msg = None
        for part in split_message(text):
            for attempt in range(1, self.send_attempts + 1):
                try:
                    msg = await bot.send_message(chat_id=chat_id, text=part, **kwargs)
                    break
                except BadRequest:  # subclass of NetworkError, but retrying does not help
                    raise
                except NetworkError as e:
                    if attempt == self.send_attempts:
                        raise
                    logger.warning(f"Telegram send failed, attempt {attempt}: {e}")
                    await asyncio.sleep(self.send_retry_delay)
        return msg

    async def send_telegram_notif(self, notif, edit_last=None):
        if self.disabled:
            return None

        msgs = {}
        edit_last = edit_last or {}

        for chat_id in self.registered_chat_ids_set:
            last_msg = defvalkey(edit_last, chat_id)
            logger.info(f"Sending telegram notif {notif}, chat id: {chat_id}, have last: {last_msg is not None}")

            msg = None
            if last_msg:
                try:
                    await self.edit_message(chat_id, last_msg.message_id, notif)
                    msg = last_msg
                except Exception as e:
                    logger.info(f"Could not edit message {last_msg} for {chat_id}: {e}", exc_info=e)

            if msg is None:
                msg = await self.send_message(chat_id, notif)

            msgs[chat_id] = msg
        return msgs

    async def send_message(self, chat_id, text, **kwargs):
        if self.disabled:
            return None

        return await self._send_text(self.bot_app.bot, chat_id, text, **kwargs)

    async def edit_message(self, chat_id, message_id, text, **kwargs):
        if self.disabled:
            return None

        return await self.bot_app.bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, **kwargs)

    def get_chat_ids(self):
        return self.registered_chat_ids_set

    def handler_helper(self, mtype, update: Update, context: ContextTypes.DEFAULT_TYPE) -> "CmdHelper":
        return CmdHelper(mtype, update, context, self)


class CmdHelper:
    def __init__(self, mtype, update: Update, context: ContextTypes.DEFAULT_TYPE, tbot: TelegramBot):
        self.mtype = mtype
        self.update = update
        self.context = context
        self.tbot = tbot
        self.auth_ok = False

    async def __aenter__(self) -> "CmdHelper":
        self.auth_ok = await self.tbot.check_user(self.mtype, self.update, self.context)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass

    async def reply_msg(self, text):
        await self.tbot.reply_msg(text, self.update, self.context)

    async def cmd_mute(self, mute: Mute, what: str):
        """Handles a mute command with a duration argument, e.g., /mute_tel 10m"""
        args = self.context.args or []
        try:
            mute.mute(args[0])
        except (IndexError, ValueError):
            await self.reply_msg(f"Usage: /{self.mtype} <time>, e.g. 30s, 10m, 2h or 1d")
            return
        await self.reply_msg(f"OK: muted {what} for {args[0]}")
