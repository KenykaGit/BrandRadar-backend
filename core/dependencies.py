from datetime import datetime, timedelta
from uuid import UUID

import jwt
from cachetools import TTLCache
from decouple import config
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from .database import db

SECRET_KEY = config("SECRET_KEY")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/")

# TTL-кэш пользователей: убирает SELECT к БД на каждый аутентифицированный запрос.
# maxsize=512: максимум 512 одновременно активных пользователей в кэше.
# ttl=60: пользователь перечитывается из БД раз в 60 секунд.
# При деактивации пользователя (is_active=False) изменение применится максимум через 60 сек.
# Это приемлемо для большинства сценариев — при необходимости мгновенной блокировки
# ttl следует уменьшить или реализовать инвалидацию по событию.
_USER_CACHE_TTL_SECONDS = config("USER_CACHE_TTL_SECONDS", default=60, cast=int)
_user_cache: TTLCache = TTLCache(maxsize=512, ttl=_USER_CACHE_TTL_SECONDS)


async def get_db_session():
    async for session in db.get_session():
        yield session


class TokenData(BaseModel):
    sub: UUID
    iat: int
    exp: int


def get_token_payload(token: str = Depends(oauth2_scheme)) -> TokenData:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        return TokenData.model_validate(payload)
    except (jwt.InvalidTokenError, ValidationError):
        raise HTTPException(401, detail={"message": "Токен истёк или невалиден"})


async def get_current_user(
    payload: TokenData = Depends(get_token_payload),
    session: AsyncSession = Depends(get_db_session),
):
    from repositories.user_repo import UserRepository

    user_id = payload.sub

    # Проверяем кэш — если пользователь найден, избегаем SELECT к БД
    cached_user = _user_cache.get(user_id)
    if cached_user is not None:
        # Дополнительная проверка is_active из кэша: если пользователь был
        # деактивирован, он будет заблокирован при следующей TTL-экспирации
        if not cached_user.is_active:
            raise HTTPException(423)
        return cached_user

    repo = UserRepository(session)
    user = await repo.get_by_id(user_id)
    if user is None:
        raise HTTPException(404, detail={"message": "Пользователь из токена не найден"})
    if not user.is_active:
        raise HTTPException(423)

    # Сохраняем в кэш — следующие запросы не пойдут в БД в течение TTL секунд
    _user_cache[user_id] = user
    return user


def create_access_token(user_id: str | UUID) -> str:
    if isinstance(user_id, UUID):
        user_id = str(user_id)
    iat = datetime.now()
    exp = iat + timedelta(hours=24)
    return jwt.encode(
        payload={"sub": user_id, "iat": iat, "exp": exp},
        key=SECRET_KEY,
        algorithm="HS256",
    )
