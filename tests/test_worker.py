import asyncio

from ph4monitlib.worker import AsyncWorker


def test_async_worker_survives_failing_task():
    done = []

    async def failing():
        raise RuntimeError("Timed out")

    async def main():
        worker = AsyncWorker()

        async def finish():
            done.append(True)
            worker.stop()

        worker.enqueue(failing())
        worker.enqueue(finish())
        await asyncio.wait_for(worker.work(), timeout=5)

    asyncio.run(main())
    assert done == [True]
