class ApiError(Exception):
    """Raised anywhere in the service; turned into {"error": {...}} by main.py."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
