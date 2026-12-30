"""Tests for core.logger module."""

import json
import logging
import sys
from unittest.mock import MagicMock, patch

import jasil.correlation as jasil_correlation
import pytest

import core.logger as core_logger
import core.middleware_request_id as core_middleware_request_id

# Several tests run the application's logging setup, which would leave its level and handlers to the tests after.
pytestmark = pytest.mark.usefixtures("preserved_loggers")


class TestRequestIdFilter:
    """Tests for RequestIdFilter class."""

    @pytest.fixture(autouse=True)
    def _isolated_correlation(self):
        jasil_correlation.reset()
        jasil_correlation.configure_provider(lambda: core_middleware_request_id.get_request_id() or None)
        yield
        jasil_correlation.reset()

    @staticmethod
    def _record() -> logging.LogRecord:
        return logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="/f.py",
            lineno=1,
            msg="msg",
            args=(),
            exc_info=None,
        )

    def test_adds_request_id_to_record(self):
        record = self._record()
        token = core_middleware_request_id.request_id_ctx.set("req-abc")
        try:
            result = core_logger.RequestIdFilter().filter(record)
        finally:
            core_middleware_request_id.request_id_ctx.reset(token)
        assert result is True
        assert record.request_id == "req-abc"

    def test_correlation_scope_wins_over_the_request_id(self):
        record = self._record()
        token = core_middleware_request_id.request_id_ctx.set("req-abc")
        try:
            with jasil_correlation.correlation_scope("abc"):
                core_logger.RequestIdFilter().filter(record)
        finally:
            core_middleware_request_id.request_id_ctx.reset(token)
        assert record.request_id == "abc"

    def test_correlation_scope_without_a_request(self):
        record = self._record()
        with jasil_correlation.correlation_scope("abc"):
            core_logger.RequestIdFilter().filter(record)
        assert record.request_id == "abc"

    def test_empty_without_a_request_or_scope(self):
        record = self._record()
        core_logger.RequestIdFilter().filter(record)
        assert record.request_id == ""

    def test_empty_when_no_provider_is_installed(self):
        jasil_correlation.reset()
        record = self._record()
        core_logger.RequestIdFilter().filter(record)
        assert record.request_id == ""


class TestJsonFormatter:
    """Tests for JsonFormatter class."""

    def test_format_basic(self):
        formatter = core_logger.JsonFormatter()
        record = logging.LogRecord(
            name="test_logger",
            level=logging.INFO,
            pathname="/f.py",
            lineno=1,
            msg="hello world",
            args=(),
            exc_info=None,
        )
        result = formatter.format(record)
        data = json.loads(result)
        assert data["level"] == "INFO"
        assert data["message"] == "hello world"
        assert data["logger"] == "test_logger"
        assert "request_id" not in data
        assert "exception" not in data
        assert "context" not in data
        assert "timestamp" in data

    def test_format_with_request_id(self):
        formatter = core_logger.JsonFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="/f.py",
            lineno=1,
            msg="msg",
            args=(),
            exc_info=None,
        )
        record.request_id = "req-123"
        result = formatter.format(record)
        data = json.loads(result)
        assert data["request_id"] == "req-123"

    def test_format_with_exc_info(self):
        formatter = core_logger.JsonFormatter()
        try:
            raise ValueError("test error detail")
        except ValueError:
            record = logging.LogRecord(
                name="test",
                level=logging.ERROR,
                pathname="/f.py",
                lineno=1,
                msg="error occurred",
                args=(),
                exc_info=sys.exc_info(),
            )
        result = formatter.format(record)
        data = json.loads(result)
        assert "exception" in data
        assert "ValueError" in data["exception"]
        assert "test error detail" in data["exception"]

    def test_format_with_context(self):
        formatter = core_logger.JsonFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="/f.py",
            lineno=1,
            msg="msg",
            args=(),
            exc_info=None,
        )
        record.user_id = 42
        record.action = "login"
        result = formatter.format(record)
        data = json.loads(result)
        assert data["context"]["user_id"] == 42
        assert data["context"]["action"] == "login"


class TestDevFormatter:
    """Tests for _DevFormatter class."""

    def test_format_basic(self):
        formatter = core_logger._DevFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="/f.py",
            lineno=1,
            msg="hello",
            args=(),
            exc_info=None,
        )
        record.request_id = ""
        result = formatter.format(record)
        assert "hello" in result
        assert "INFO" in result
        assert "test" in result

    def test_format_with_context(self):
        formatter = core_logger._DevFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="/f.py",
            lineno=1,
            msg="hello",
            args=(),
            exc_info=None,
        )
        record.request_id = ""
        record.user_id = 42
        result = formatter.format(record)
        assert "hello" in result
        assert "user_id=42" in result


class TestBuildHandlers:
    """Tests for _build_handlers function."""

    def test_production_returns_stream_handler(self):
        with (
            patch("core.config.settings.ENVIRONMENT", "production"),
            patch("core.config.settings.LOGS_DIR", ""),
        ):
            handlers = core_logger._build_handlers(logging.INFO)
        assert len(handlers) == 1
        handler = handlers[0]
        assert isinstance(handler, logging.StreamHandler)
        assert isinstance(handler.formatter, core_logger.JsonFormatter)
        assert handler.level == logging.INFO

    def test_demo_returns_stream_handler(self):
        with (
            patch("core.config.settings.ENVIRONMENT", "demo"),
            patch("core.config.settings.LOGS_DIR", ""),
        ):
            handlers = core_logger._build_handlers(logging.WARNING)
        assert len(handlers) == 1
        handler = handlers[0]
        assert isinstance(handler, logging.StreamHandler)
        assert isinstance(handler.formatter, core_logger.JsonFormatter)

    def test_development_returns_file_handler_and_console_mirror(self, tmp_path):
        with (
            patch("core.config.settings.ENVIRONMENT", "development"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
        ):
            handlers = core_logger._build_handlers(logging.DEBUG)
        assert len(handlers) == 2
        file_handler, console_handler = handlers
        assert isinstance(file_handler, logging.FileHandler)
        assert isinstance(file_handler.formatter, core_logger._DevFormatter)
        assert file_handler.level == logging.DEBUG
        assert isinstance(console_handler, logging.StreamHandler)
        assert any(isinstance(f, core_logger.ConsoleMirrorFilter) for f in console_handler.filters)

    def test_development_console_mirror_shows_the_record_context(self, tmp_path):
        with (
            patch("core.config.settings.ENVIRONMENT", "development"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
        ):
            console_handler = core_logger._build_handlers(logging.DEBUG)[1]
        record = logging.LogRecord("test", logging.WARNING, "/f.py", 1, "Onboarding required", (), None)
        record.__dict__.update(core_logger.context(console=True, setup_token="abc"))

        assert console_handler.format(record) == "WARNING:     Onboarding required | setup_token='abc'"

    def test_single_writer_rotates_the_log_file(self, tmp_path):
        with (
            patch("core.config.settings.ENVIRONMENT", "development"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
            patch("core.config.Settings.single_log_writer", True),
        ):
            file_handler = core_logger._build_handlers(logging.DEBUG)[0]
        assert isinstance(file_handler, logging.handlers.RotatingFileHandler)
        assert file_handler.maxBytes == core_logger.LOG_FILE_MAX_BYTES
        assert file_handler.backupCount == core_logger.LOG_FILE_BACKUP_COUNT

    def test_several_writers_do_not_rotate_the_log_file(self, tmp_path):
        with (
            patch("core.config.settings.ENVIRONMENT", "development"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
            patch("core.config.Settings.single_log_writer", False),
        ):
            file_handler = core_logger._build_handlers(logging.DEBUG)[0]
        assert not isinstance(file_handler, logging.handlers.RotatingFileHandler)


class TestReplaceHandlers:
    """Tests for _replace_handlers function."""

    def test_replaces_handlers(self):
        old_handler = MagicMock(spec=logging.Handler)
        new_handler = MagicMock(spec=logging.Handler)
        logger = logging.Logger("test_replace")
        logger.addHandler(old_handler)

        core_logger._replace_handlers((logger,), [new_handler])

        assert logger.handlers == [new_handler]
        assert logger.propagate is False

    def test_closes_old_handlers(self):
        old_handler = MagicMock(spec=logging.Handler)
        new_handler = MagicMock(spec=logging.Handler)
        logger = logging.Logger("test_close")
        logger.addHandler(old_handler)

        core_logger._replace_handlers((logger,), [new_handler])

        old_handler.close.assert_called_once()


class TestSetupMainLogger:
    """Tests for setup_main_logger function."""

    def test_returns_logger(self, tmp_path):
        with (
            patch("core.config.settings.ENVIRONMENT", "development"),
            patch("core.config.settings.LOG_LEVEL", "debug"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
        ):
            logger = core_logger.setup_main_logger()
        assert isinstance(logger, logging.Logger)
        assert logger.name == "main_logger"

    def test_logger_has_correct_level(self, tmp_path):
        with (
            patch("core.config.settings.ENVIRONMENT", "development"),
            patch("core.config.settings.LOG_LEVEL", "error"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
        ):
            logger = core_logger.setup_main_logger()
        assert logger.level == logging.ERROR

    def test_default_level_for_invalid_config(self, tmp_path):
        with (
            patch("core.config.settings.ENVIRONMENT", "development"),
            patch("core.config.settings.LOG_LEVEL", "invalid_level"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
        ):
            logger = core_logger.setup_main_logger()
        assert logger.level == logging.WARNING

    def test_safeuploads_audit_logger_propagates(self, tmp_path):
        with (
            patch("core.config.settings.ENVIRONMENT", "development"),
            patch("core.config.settings.LOG_LEVEL", "warning"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
        ):
            core_logger.setup_main_logger()
        assert logging.getLogger("safeuploads.audit").propagate is True

    def test_jasil_records_reach_the_app_handlers_in_json(self, capsys):
        with (
            patch("core.config.settings.ENVIRONMENT", "production"),
            patch("core.config.settings.LOG_LEVEL", "warning"),
            patch("core.config.settings.LOGS_DIR", ""),
        ):
            core_logger.setup_main_logger()

        jasil_logger = logging.getLogger("jasil.jobs.runner")
        jasil_logger.warning("job failed")

        parsed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert parsed["message"] == "job failed"
        assert logging.getLogger("jasil").propagate is False


class TestGetLogger:
    """Tests for get_logger function."""

    def test_returns_root_logger_without_name(self):
        assert core_logger.get_logger().name == core_logger.ROOT_LOGGER_NAME

    def test_returns_child_of_root_logger(self):
        logger = core_logger.get_logger("modules.activities.activity.crud")
        assert logger.name == f"{core_logger.ROOT_LOGGER_NAME}.modules.activities.activity.crud"
        assert logger.parent is not None

    def test_does_not_double_prefix(self):
        name = f"{core_logger.ROOT_LOGGER_NAME}.already.prefixed"
        assert core_logger.get_logger(name).name == name

    def test_root_name_returns_root(self):
        assert core_logger.get_logger(core_logger.ROOT_LOGGER_NAME).name == core_logger.ROOT_LOGGER_NAME


class TestContext:
    """Tests for the context helper."""

    def test_drops_none_values(self):
        assert core_logger.context(activity_id=7, gear_id=None) == {"activity_id": 7}

    def test_namespaces_reserved_keys(self):
        assert core_logger.context(module="strava") == {"ctx_module": "strava"}

    def test_console_flag(self):
        assert core_logger.context(console=True) == {core_logger.CONSOLE_FIELD: True}

    def test_console_absent_by_default(self):
        assert core_logger.CONSOLE_FIELD not in core_logger.context(user_id=1)

    def test_fields_named_at_run_time_are_attached_like_keyword_fields(self):
        extra = core_logger.context({"strava_activity_id": 9, "lap": None, "module": "strava"}, user_id=1)

        assert extra == {"strava_activity_id": 9, "ctx_module": "strava", "user_id": 1}


class TestConsoleMirrorFilter:
    """Tests for ConsoleMirrorFilter class."""

    def _record(self, **extra):
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="/f.py",
            lineno=1,
            msg="msg",
            args=(),
            exc_info=None,
        )
        for key, value in extra.items():
            setattr(record, key, value)
        return record

    def test_passes_flagged_record(self):
        assert core_logger.ConsoleMirrorFilter().filter(self._record(console=True)) is True

    def test_rejects_unflagged_record(self):
        assert core_logger.ConsoleMirrorFilter().filter(self._record()) is False


class TestWebSocketKeepaliveFilter:
    """Tests for WebSocketKeepaliveFilter and its wiring in setup_main_logger."""

    def _record(self, msg, *args):
        return logging.LogRecord(
            name="uvicorn.error",
            level=logging.DEBUG,
            pathname="/f.py",
            lineno=1,
            msg=msg,
            args=args,
            exc_info=None,
        )

    def test_drops_keepalive_frames(self):
        filter_ = core_logger.WebSocketKeepaliveFilter()
        for msg, frame in (
            ("> %s", "PING 62 54 ea a6 [binary, 4 bytes]"),
            ("< %s", "PONG 62 54 ea a6 [binary, 4 bytes]"),
        ):
            assert filter_.filter(self._record(msg, frame)) is False

    def test_keeps_other_records(self):
        filter_ = core_logger.WebSocketKeepaliveFilter()
        assert filter_.filter(self._record("< %s", "TEXT 'hi' [2 bytes]")) is True
        assert filter_.filter(self._record("WebSocket connection made")) is True

    def _setup(self, tmp_path, frames):
        with (
            patch("core.config.settings.ENVIRONMENT", "development"),
            patch("core.config.settings.LOG_LEVEL", "debug"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
            patch("core.config.settings.LOG_WEBSOCKET_FRAMES", frames),
        ):
            core_logger.setup_main_logger()

    def test_setup_attaches_filter_by_default(self, tmp_path):
        uvicorn_logger = logging.getLogger("uvicorn.error")
        self._setup(tmp_path, frames=False)
        self._setup(tmp_path, frames=False)
        assert uvicorn_logger.filters.count(core_logger._WEBSOCKET_KEEPALIVE_FILTER) == 1
        uvicorn_logger.removeFilter(core_logger._WEBSOCKET_KEEPALIVE_FILTER)

    def test_setup_leaves_frames_when_enabled(self, tmp_path):
        uvicorn_logger = logging.getLogger("uvicorn.error")
        self._setup(tmp_path, frames=False)
        self._setup(tmp_path, frames=True)
        assert core_logger._WEBSOCKET_KEEPALIVE_FILTER not in uvicorn_logger.filters


class TestEndToEnd:
    """A record logged through a module logger reaches the configured handlers."""

    def test_module_logger_record_carries_name_and_context(self, tmp_path):
        with (
            patch("core.config.settings.ENVIRONMENT", "production"),
            patch("core.config.settings.LOG_LEVEL", "debug"),
            patch("core.config.settings.LOGS_DIR", str(tmp_path)),
        ):
            core_logger.setup_main_logger()

        logger = core_logger.get_logger("modules.activities.activity.crud")
        records: list[logging.LogRecord] = []

        class _Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        capture = _Capture()
        logging.getLogger(core_logger.ROOT_LOGGER_NAME).addHandler(capture)
        try:
            logger.warning("stored", extra=core_logger.context(activity_id=42, gear_id=None))
        finally:
            logging.getLogger(core_logger.ROOT_LOGGER_NAME).removeHandler(capture)

        assert len(records) == 1
        record = records[0]
        assert record.name == f"{core_logger.ROOT_LOGGER_NAME}.modules.activities.activity.crud"
        assert record.levelno == logging.WARNING
        assert record.activity_id == 42
        assert not hasattr(record, "gear_id")
        assert json.loads(core_logger.JsonFormatter().format(record))["context"] == {"activity_id": 42}


class TestSlowapiLimitExceededFilter:
    """slowapi's per-request line duplicates the 429 handler's log; its outage lines must stay."""

    @staticmethod
    def _record(message: str) -> logging.LogRecord:
        return logging.LogRecord("slowapi", logging.WARNING, __file__, 1, message, None, None)

    def test_drops_the_limit_exceeded_line(self):
        record = self._record("ratelimit %s (%s) exceeded at endpoint: %s")

        assert core_logger._SlowapiLimitExceededFilter().filter(record) is False

    def test_keeps_the_storage_outage_line(self):
        record = self._record("Rate limit storage unreachable - falling back to in-memory storage")

        assert core_logger._SlowapiLimitExceededFilter().filter(record) is True
