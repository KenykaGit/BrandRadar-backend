from json import JSONDecodeError
from typing import Type

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError


class BaseHTTPException(Exception):
    status_code: int
    code: str
    message: str


class BAD_REQUEST_400(BaseHTTPException):
    def __init__(self):
        self.status_code = 400
        self.code = "BAD_REQUEST"
        self.message = "Невалидный JSON"


class UNAUTHORIZED_401(BaseHTTPException):
    def __init__(self):
        self.status_code = 401
        self.code = "UNAUTHORIZED"
        self.message = "Отсутствует токен аутентификации"


class FORBIDDEN_403(BaseHTTPException):
    def __init__(self):
        self.status_code = 403
        self.code = "FORBIDDEN"
        self.message = "Недостаточно прав для выполнения операции"


class NOT_FOUND_404(BaseHTTPException):
    def __init__(self):
        self.status_code = 404
        self.code = "NOT_FOUND"
        self.message = "Ресурс не найден"


class CONFLICT_409(BaseHTTPException):
    def __init__(self):
        self.status_code = 409
        self.code = "EMAIL_ALREADY_EXISTS"
        self.message = "Пользователь с таким email уже существует"


class UNPROCESSABLE_CONTENT_422(BaseHTTPException):
    def __init__(self):
        self.status_code = 422
        self.code = "VALIDATION_FAILED"
        self.message = "Некоторые поля не прошли валидацию"


class LOCKED_423(BaseHTTPException):
    def __init__(self):
        self.status_code = 423
        self.code = "USER_INACTIVE"
        self.message = "Пользователь деактивирован"


class INTERNAL_ERROR_500(BaseHTTPException):
    def __init__(self):
        self.status_code = 500
        self.code = "INTERNAL_SERVER_ERROR"
        self.message = "Сервер не выдержал вашей крутости 😎😎"


class NOT_IMPLEMENTED_501(BaseHTTPException):
    def __init__(self):
        self.status_code = 501
        self.code = "NOT_IMPLEMENTED"
        self.message = "Функциональность не реализована"


class SERVICE_UNAVAILABLE_503(BaseHTTPException):
    def __init__(self):
        self.status_code = 503
        self.code = "SERVICE_UNAVAILABLE"
        self.message = "Сервер еще запускается, ожидайте"


EXCEPTION_CODES: dict[int, Type[BaseHTTPException]] = {
    400: BAD_REQUEST_400,
    401: UNAUTHORIZED_401,
    403: FORBIDDEN_403,
    404: NOT_FOUND_404,
    409: CONFLICT_409,
    422: UNPROCESSABLE_CONTENT_422,
    423: LOCKED_423,
    500: INTERNAL_ERROR_500,
    501: NOT_IMPLEMENTED_501,
    503: SERVICE_UNAVAILABLE_503,
}


async def parse_error(status_code: int, url_path: str, detail: str | dict | None = None, **kwargs):
    # Если код ошибки не зарегистрирован — используем 500 как безопасный fallback
    exc = EXCEPTION_CODES.get(status_code, INTERNAL_ERROR_500)()

    if detail and isinstance(detail, dict):
        # detail перекрывает дефолтные значения из EXCEPTION_CODES:
        # значение из detail имеет приоритет, дефолт — запасной вариант.
        exc.code = detail.pop("code", None) or exc.code
        exc.message = detail.pop("message", None) or exc.message
        kwargs.update(detail)

    if exc.status_code == 400:
        kwargs["details"] = {"hint": "Проверьте запятые/кавычки"}

    return {
        "code": exc.code,
        "message": exc.message,
        "path": url_path,
        **kwargs,
    }


async def parse_validation_error(validation_error: ValidationError, url_path: str):
    if isinstance(validation_error.__cause__, JSONDecodeError):
        return BAD_REQUEST_400()

    errors = []

    for error in validation_error.errors():
        msg = error.get("msg", "")
        rejectedValue = error.get("input", None)
        field = ""

        loc_tuple = error.get("loc")
        if loc_tuple:
            if loc_tuple[0] in ("body", "path", "query"):
                field = ".".join(map(str, loc_tuple[1:]))
            else:
                field = ".".join(map(str, loc_tuple))

        errors.append({"field": field, "issue": msg, "rejectedValue": rejectedValue})

    return await parse_error(422, url_path, fieldErrors=errors)


async def base_exception_handler(request: Request, http_exc: HTTPException):
    response = await parse_error(http_exc.status_code, request.url.path, detail=http_exc.detail)

    return JSONResponse(status_code=http_exc.status_code, content=response)


async def internal_error_handler(request: Request, exc: Exception):
    response = await parse_error(500, request.url.path)

    return JSONResponse(status_code=500, content=response)


async def validation_error_handler(request: Request, error: ValidationError):
    if isinstance(error.__cause__, JSONDecodeError):
        raise HTTPException(400)

    response = await parse_validation_error(error, request.url.path)

    return JSONResponse(status_code=422, content=response)
