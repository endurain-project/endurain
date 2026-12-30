"""What the entry points share: the isolation of a startup task and the signals that stop a process."""

import asyncio
import os
import signal
import threading

import pytest

import bootstrap


@pytest.fixture
def server_stops():
    """Stand for the web server: its SIGTERM handler, installed before the application starts, records each call."""
    calls: list[int] = []
    previous = signal.signal(signal.SIGTERM, lambda signum, _frame: calls.append(signum))
    yield calls
    signal.signal(signal.SIGTERM, previous)


class TestDrainOnSigterm:
    async def test_it_reports_stopping_at_once_and_stops_the_server_after_the_drain(self, server_stops):
        stopping = threading.Event()
        bootstrap.drain_on_sigterm(stopping, 0.3)

        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0.05)
        assert stopping.is_set()
        assert server_stops == []

        async with asyncio.timeout(5):
            while not server_stops:
                await asyncio.sleep(0.01)
        assert server_stops == [signal.SIGTERM]

    async def test_without_a_drain_the_server_stops_at_once(self, server_stops):
        stopping = threading.Event()
        bootstrap.drain_on_sigterm(stopping, 0)

        os.kill(os.getpid(), signal.SIGTERM)

        assert stopping.is_set()
        assert server_stops == [signal.SIGTERM]

    async def test_a_second_signal_ends_the_drain(self, server_stops):
        bootstrap.drain_on_sigterm(threading.Event(), 60)

        os.kill(os.getpid(), signal.SIGTERM)
        os.kill(os.getpid(), signal.SIGTERM)

        assert server_stops == [signal.SIGTERM]

    async def test_it_leaves_a_process_without_a_server_handler_alone(self):
        previous = signal.signal(signal.SIGTERM, signal.SIG_DFL)
        try:
            bootstrap.drain_on_sigterm(threading.Event(), 0)

            assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
        finally:
            signal.signal(signal.SIGTERM, previous)


class TestStopOnSignal:
    @pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
    def test_a_shutdown_signal_sets_the_stop_event(self, signum):
        previous = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
        stop = threading.Event()
        try:
            bootstrap.stop_on_signal(stop)
            os.kill(os.getpid(), signum)
            assert stop.wait(5)
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)


class TestSafeRun:
    def test_a_task_that_raises_is_logged_with_its_label_and_returns_nothing(self, app_log):
        def refuse() -> None:
            raise RuntimeError("provider is down")

        assert bootstrap.safe_run("sync_provider", refuse) is None

        (record,) = [record for record in app_log.records if record.getMessage() == "Startup task failed"]
        assert (record.levelname, record.task) == ("ERROR", "sync_provider")
        assert isinstance(record.exc_info[1], RuntimeError)

    def test_a_task_that_succeeds_returns_its_result_with_its_arguments(self):
        assert bootstrap.safe_run("add", lambda left, right=0: left + right, 2, right=3) == 5
