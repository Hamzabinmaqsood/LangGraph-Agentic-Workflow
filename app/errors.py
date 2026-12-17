class ServiceError(Exception):
    """Only static, client-safe messages may cross an API boundary."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message
