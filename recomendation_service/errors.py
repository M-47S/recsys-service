# recommendation_service/errors.py

class DatabaseConnectionError(Exception):
    """Ошибка подключения к базе данных."""

    def __init__(
        self,
        message: str,
        host: str | None = None,
        port: int | None = None,
        details: str | None = None,
    ):
        super().__init__(message)
        self.host = host
        self.port = port
        self.details = details

    def __str__(self) -> str:
        base = super().__str__()
        parts = [base]
        if self.host is not None:
            parts.append(f"host={self.host}")
        if self.port is not None:
            parts.append(f"port={self.port}")
        if self.details is not None:
            parts.append(f"details={self.details}")
        return ", ".join(parts)