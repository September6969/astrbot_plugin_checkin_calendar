"""有界后台线程与动画结算任务的所有权。"""

import asyncio


class BlockingWorker:
    """一个槽位。等待取消后，底层函数仍占用槽位直到真正退出。"""

    def __init__(self):
        self._task = None
        self._closed = False

    def start(self, function, /, *args, **kwargs):
        if self._closed or (self._task is not None and not self._task.done()):
            return None
        self._task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
        self._task.add_done_callback(self._finished)
        return self._task

    def _finished(self, task):
        if self._task is task:
            self._task = None
        if not task.cancelled():
            task.exception()

    async def drain(self):
        if self._task is not None:
            await asyncio.shield(asyncio.gather(self._task, return_exceptions=True))

    async def close(self):
        self._closed = True
        await self.drain()


class AnimationRuntime:
    """全插件共用一个 GIF 槽，并最多并行准备一张动画结算图。"""

    def __init__(self):
        self._encoder = BlockingWorker()
        self._result = None
        self.closed = False

    def start_gif(self, function, /, *args, **kwargs):
        if self.closed:
            return None
        return self._encoder.start(function, *args, **kwargs)

    def start_result(self, make_coroutine):
        if self.closed or (self._result is not None and not self._result.done()):
            return None
        self._result = asyncio.create_task(make_coroutine())
        self._result.add_done_callback(self._result_finished)
        return self._result

    def _result_finished(self, task):
        if self._result is task:
            self._result = None
        if not task.cancelled():
            task.exception()

    async def close(self):
        self.closed = True
        result = self._result
        if result is not None:
            if not result.cancelling():
                result.cancel()
            await asyncio.gather(result, return_exceptions=True)
        await self._encoder.close()
