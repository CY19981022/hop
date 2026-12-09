"""Rate limiting."""


class RateLimiter:
    def allow(self) -> bool:
        raise NotImplementedError
