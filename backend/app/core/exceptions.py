"""
Custom exceptions for the application.
"""


class AppException(Exception):
    """Base exception for the application."""
    
    def __init__(self, message: str, status_code: int = 500):
        self.message = message
        self.status_code = status_code
        super().__init__(self.message)


class ValidationError(AppException):
    """Invalid input data."""
    
    def __init__(self, message: str):
        super().__init__(message, status_code=400)


class NotFoundError(AppException):
    """Resource not found."""
    
    def __init__(self, message: str):
        super().__init__(message, status_code=404)


class DatabaseError(AppException):
    """Database operation failed."""
    
    def __init__(self, message: str):
        super().__init__(message, status_code=500)


class CacheError(AppException):
    """Redis/cache operation failed."""
    
    def __init__(self, message: str):
        super().__init__(message, status_code=500)


class ConfigurationError(AppException):
    """Configuration is invalid or missing."""
    
    def __init__(self, message: str):
        super().__init__(message, status_code=500)
