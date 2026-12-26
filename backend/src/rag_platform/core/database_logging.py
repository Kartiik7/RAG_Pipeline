import logging

database_logger = logging.getLogger("rag_platform.database")


def log_database_failure(exc: Exception) -> None:
    driver_exception = getattr(exc, "orig", None)
    if not isinstance(driver_exception, BaseException):
        driver_exception = None

    details: dict[str, str | None] = {
        "exception_class": type(exc).__name__,
        "driver_exception_class": (
            type(driver_exception).__name__ if driver_exception is not None else None
        ),
    }
    original_message = str(driver_exception if driver_exception is not None else exc)
    if "ProactorEventLoop" in original_message:
        details["hint"] = "windows_event_loop"

    database_logger.warning("Database operation failed", extra=details)
