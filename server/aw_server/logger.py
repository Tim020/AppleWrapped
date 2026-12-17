import logging
from logging.handlers import RotatingFileHandler


logger = logging.getLogger("AppleWrapped")
_ALL_LOGGERS = [
    logger,
    logging.getLogger("tornado.access"),
    logging.getLogger("tornado.application"),
    logging.getLogger("tornado.general"),
]
_FORMAT = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")


def get_logger(name: str | None = None):
    return logger.getChild(name) if name else logger


def configure_logging(level: str = "INFO", log_path: str | None = None):
    handlers = [logging.StreamHandler()]
    if log_path:
        handlers.append(
            RotatingFileHandler(log_path, maxBytes=20 * 1024 * 1024, backupCount=5)
        )
    for handler in handlers:
        handler.setFormatter(_FORMAT)

    for target in _ALL_LOGGERS:
        target.handlers = list(handlers)
        target.setLevel(level)
        target.propagate = False
