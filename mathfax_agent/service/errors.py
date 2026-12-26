"""Errors that carry the HTTP status the web layer answers with."""

from __future__ import annotations


class ServiceError(Exception):
    def __init__(self, status: int, code: str, detail: str, **extra: object) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail, self.extra = status, code, detail, extra


def not_found(what: str) -> ServiceError:
    return ServiceError(404, "NOT_FOUND", f"{what} was not found")
