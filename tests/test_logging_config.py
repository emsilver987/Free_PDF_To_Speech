import logging

from backend.logging_config import configure_logging


def own_handlers():
    return [h for h in logging.getLogger().handlers if getattr(h, "_document_to_speech_handler", False)]


def test_logs_to_console_and_file(make_settings, tmp_path):
    configure_logging(make_settings(LOG_FILE=str(tmp_path / "logs" / "app.log"), LOG_LEVEL="INFO"))
    try:
        logging.getLogger("test.logger").info("hello log file")
        for handler in own_handlers():
            handler.flush()
        text = (tmp_path / "logs" / "app.log").read_text()
        assert "INFO" in text and "test.logger: hello log file" in text
        assert len(own_handlers()) == 2
    finally:
        configure_logging(make_settings())


def test_reconfiguring_does_not_stack_handlers(make_settings):
    configure_logging(make_settings())
    configure_logging(make_settings())
    assert len(own_handlers()) == 1   # console only (LOG_FILE is empty)


def test_log_level_is_applied(make_settings):
    configure_logging(make_settings(LOG_LEVEL="WARNING"))
    try:
        assert logging.getLogger().level == logging.WARNING
    finally:
        configure_logging(make_settings())
