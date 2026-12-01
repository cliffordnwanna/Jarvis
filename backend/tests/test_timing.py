import asyncio
import time
import unittest

from backend.utils import timing


class TimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_span_records_and_accumulates(self):
        timing.start()
        with timing.span("a"):
            time.sleep(0.02)
        with timing.span("a"):
            time.sleep(0.02)
        snap = timing.snapshot()
        self.assertGreaterEqual(snap["a"], 35)

    async def test_no_collector_is_a_noop(self):
        asyncio.get_event_loop()
        # a fresh task context has no collector installed
        async def inner():
            with timing.span("x"):
                pass
            return timing.snapshot()
        ctx_result = await asyncio.get_event_loop().run_in_executor(None, lambda: asyncio.run(inner()))
        self.assertEqual(ctx_result, {})

    async def test_spans_inside_threads_and_parallel_tasks_share_the_request_collector(self):
        timing.start()

        def blocking():
            with timing.span("thread"):
                time.sleep(0.02)

        async def task():
            with timing.span("task"):
                await asyncio.sleep(0.02)
        await asyncio.gather(asyncio.to_thread(blocking), task())
        snap = timing.snapshot()
        self.assertIn("thread", snap)
        self.assertIn("task", snap)

    async def test_requests_do_not_leak_into_each_other(self):
        async def request(name, delay):
            timing.start()
            with timing.span(name):
                await asyncio.sleep(delay)
            return timing.snapshot()
        a, b = await asyncio.gather(request("a", 0.01), request("b", 0.01))
        self.assertEqual(list(a), ["a"])
        self.assertEqual(list(b), ["b"])

    async def test_mark_and_log_line_emit_numbers_only(self):
        timing.start()
        timing.mark("before_model_total", 123)
        with self.assertLogs("backend.utils.timing", level="INFO") as logs:
            timing.log_line("agent")
        self.assertIn("before_model_total=123", logs.output[0])


if __name__ == "__main__":
    unittest.main()
