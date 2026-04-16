"""Application entrypoint for running async APScheduler jobs.

Dashboard UI is intended to run as a separate process:
    uvicorn dashboard.app:app --reload
"""

from __future__ import annotations

import asyncio
import logging
import signal

from services.scheduler import AppScheduler, create_scheduler_from_env

LOG_FORMAT: str = "%(asctime)s %(levelname)s [%(name)s] %(message)s"


async def _run_scheduler_forever(*, scheduler: AppScheduler) -> None:
    stop_event: asyncio.Event = asyncio.Event()
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()

    def _request_stop() -> None:
        logging.getLogger(__name__).info("Shutdown signal received")
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
        except NotImplementedError:
            # Windows event loop may not support signal handlers.
            pass

    scheduler.start()
    await stop_event.wait()
    await scheduler.shutdown()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    scheduler: AppScheduler = create_scheduler_from_env()
    asyncio.run(_run_scheduler_forever(scheduler=scheduler))


if __name__ == "__main__":
    main()
