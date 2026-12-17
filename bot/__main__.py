"""Application entry point & scheduler startup."""

from __future__ import annotations

import asyncio
import logging
import os
import signal

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo

from bot.config import get_settings
from bot.container import Container
from bot.db.database import Database
from bot.handlers import chat, commands, payments
from bot.middlewares import ContainerMiddleware
from bot.services.billing import BillingService
from bot.services.memory import MemoryService
from bot.services.scheduler import CheckinScheduler

logger = logging.getLogger(__name__)


async def set_default_commands(bot: Bot) -> None:
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Hello"),
            BotCommand(command="premium", description="Subscriptions & photos 💎"),
            BotCommand(command="status", description="Subscription status 💎"),
            BotCommand(command="gallery", description="Your photos 💕"),
            BotCommand(command="referral", description="Invite friends 💎"),
            BotCommand(command="reset", description="Clear recent history"),
            BotCommand(command="memory", description="What Aura remembers"),
            BotCommand(command="paysupport", description="Payment support 💳"),
        ]
    )


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = get_settings()

    db = Database(settings.db_path)
    await db.connect()

    bot = Bot(token=settings.bot_token)
    memory = MemoryService(db)
    billing = BillingService(db, settings)
    container = Container(settings=settings, db=db, bot=bot, memory=memory, billing=billing)
    container.debouncer = chat.Debouncer(container)
    scheduler = CheckinScheduler(container)

    dp = Dispatcher()
    container_mw = ContainerMiddleware(container)
    dp.message.middleware(container_mw)
    dp.callback_query.middleware(container_mw)
    # Needed by the pre-checkout validator (price / payload / age checks).
    dp.pre_checkout_query.middleware(container_mw)
    dp.include_router(commands.router)
    dp.include_router(payments.router)
    dp.include_router(chat.router)

    async def on_startup() -> None:
        await set_default_commands(bot)
        try:
            await bot.set_my_description(
                "Companion AI — chat, voice and photos. Fictional character."
            )
        except Exception:
            logger.exception("Failed to set bot description")
        if settings.miniapp_url:
            try:
                await bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(
                        text="Aura 💎", web_app=WebAppInfo(url=settings.miniapp_url)
                    )
                )
                logger.info("Mini App menu button set")
            except Exception:
                logger.exception("Failed to set Mini App menu button")
        try:
            # Turn OFF Telegram's privacy mode so the bot receives normal
            # messages and voice notes (the chat itself stays private 1:1).
            await bot.set_my_default_administrator_rights(rights=None, for_channels=False)
            logger.info("Privacy mode disabled")
        except Exception:
            logger.exception("Failed to disable privacy mode")
        scheduler.start()
        logger.info("Aura is up and running")

    async def on_shutdown() -> None:
        scheduler.shutdown()
        await db.close()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    # Do NOT drop pending updates: while the bot was down, Telegram may have
    # queued `successful_payment` messages — dropping them means users pay
    # and never receive what they bought.
    await bot.delete_webhook(drop_pending_updates=False)
    await dp.start_polling(
        bot,
        handle_signals=False,
        allowed_updates=dp.resolve_used_update_types(),
    )


def run() -> None:
    # systemd sends SIGTERM on stop. aiogram's default signal handling stops
    # polling but the process then hangs in asyncio.run()'s task cleanup until
    # systemd SIGKILLs it ~90s later. Exit immediately instead — SQLite runs in
    # WAL mode, so an immediate exit is safe.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda signum, frame: os._exit(0))
    asyncio.run(main())


if __name__ == "__main__":
    run()
