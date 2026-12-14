import re

from gunicorn.glogging import Logger

_TOKEN_PATH = re.compile(r"(/accounts/(?:invite|reset)/)[^/?\s]+")


def redact_token_path(path: str) -> str:
    return _TOKEN_PATH.sub(r"\1[redacted]", path)


class RedactingGunicornLogger(Logger):
    """Keeps one-time link tokens out of the gunicorn access log."""

    def access(self, resp, req, environ, request_time):
        safe = dict(environ)
        for key in ("PATH_INFO", "RAW_URI"):
            if key in safe:
                safe[key] = redact_token_path(safe[key])
        super().access(resp, req, safe, request_time)
