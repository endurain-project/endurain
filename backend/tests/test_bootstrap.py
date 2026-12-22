"""What the entry points share: the isolation of a startup task and the signals that stop a process."""

import os
import signal
import threading

import pytest

import bootstrap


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
