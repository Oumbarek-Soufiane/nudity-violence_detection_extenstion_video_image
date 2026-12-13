"""Dynamic micro-batching with a bounded queue.

Requests put one image on the queue and await a future. A worker takes the first
waiting image, then keeps collecting until it has `max_batch` images or `max_wait_ms`
has passed, runs every model once on the whole batch in a worker thread, and resolves
each future. When the queue is full, `submit` raises QueueFull straight away so the
API can answer 503 instead of letting latency grow without limit (back-pressure).
"""
from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from PIL import Image


class QueueFull(Exception):
    pass


@dataclass
class _Job:
    image: Image.Image
    future: asyncio.Future
    enqueued: float = field(default_factory=time.perf_counter)


BatchFn = Callable[[Sequence[Image.Image]], list[dict]]


class MicroBatcher:
    def __init__(self, run_batch: BatchFn, max_batch: int, max_wait_ms: float, queue_size: int,
                 on_batch: Optional[Callable[[int, float, float], None]] = None):
        self.run_batch = run_batch
        self.max_batch = max(1, max_batch)
        self.max_wait = max(0.0, max_wait_ms) / 1000.0
        self.queue: asyncio.Queue[_Job] = asyncio.Queue(maxsize=queue_size)
        self.on_batch = on_batch          # (batch_size, seconds_in_queue_of_oldest, inference_seconds)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="inference")
        self._worker: Optional[asyncio.Task] = None

    def start(self) -> None:
        if self._worker is None:
            self._worker = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        if self._worker:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
            self._worker = None
        self._executor.shutdown(wait=False, cancel_futures=True)

    @property
    def depth(self) -> int:
        return self.queue.qsize()

    async def submit(self, image: Image.Image) -> dict:
        job = _Job(image, asyncio.get_running_loop().create_future())
        try:
            self.queue.put_nowait(job)
        except asyncio.QueueFull:
            raise QueueFull() from None
        return await job.future

    async def _collect(self) -> list[_Job]:
        jobs = [await self.queue.get()]
        deadline = time.perf_counter() + self.max_wait
        while len(jobs) < self.max_batch:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                # take whatever is already waiting, without waiting longer
                while len(jobs) < self.max_batch and not self.queue.empty():
                    jobs.append(self.queue.get_nowait())
                break
            try:
                jobs.append(await asyncio.wait_for(self.queue.get(), remaining))
            except asyncio.TimeoutError:
                break
        return jobs

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            jobs = await self._collect()
            jobs = [j for j in jobs if not j.future.cancelled()]
            if not jobs:
                continue
            started = time.perf_counter()
            try:
                results = await loop.run_in_executor(self._executor, self.run_batch, [j.image for j in jobs])
            except Exception as exc:  # one bad batch must not kill the worker
                for j in jobs:
                    if not j.future.done():
                        j.future.set_exception(exc)
                continue
            elapsed = time.perf_counter() - started
            if self.on_batch:
                self.on_batch(len(jobs), started - jobs[0].enqueued, elapsed)
            for j, r in zip(jobs, results):
                if not j.future.done():
                    j.future.set_result(r)
