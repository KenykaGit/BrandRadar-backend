from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.dependencies import create_access_token
from models.users import User
from repositories.user_repo import UserRepository
from schemas.user import UserCreate, UserRead, UserResponseWithToken, UserUpdate


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self.repository = UserRepository(session)

    # ------------------------------------------------------------------
    # Uniqueness guards
    # ------------------------------------------------------------------

    async def _check_email_free(self, email: str) -> None:
        if await self.repository.get_by_email(email) is not None:
            raise HTTPException(
                409,
                detail={"message": "Пользователь с такой почтой уже существует"},
            )

    async def _check_username_free(self, username: str) -> None:
        if await self.repository.get_by_username(username) is not None:
            raise HTTPException(
                409,
                detail={"message": "Пользователь с таким именем уже существует"},
            )

    # ------------------------------------------------------------------
    # Registration & profile
    # ------------------------------------------------------------------

    async def register(self, data: UserCreate) -> User:
        await self._check_email_free(data.email)
        await self._check_username_free(data.username)
        return await self.repository.create(data)

    async def update_me(self, user: User, data: UserUpdate) -> User:
        if data.email is not None and data.email != user.email:
            await self._check_email_free(data.email)
        if data.username is not None and data.username != user.username:
            await self._check_username_free(data.username)
        return await self.repository.update(user, data)

    async def deactivate_me(self, user: User) -> None:
        await self.repository.deactivate(user)

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    async def authenticate_user(self, username: str, password: str) -> User:
        result = await self.repository.authenticate(username, password)
        if result.status_code == 423:
            raise HTTPException(423)
        if result.status_code == 401:
            raise HTTPException(401, detail={"message": "Неверный логин или пароль"})
        # Гарантируем наличие user, так как status_code == 200 означает успешную аутентификацию
        if result.user is None:
            raise HTTPException(401, detail={"message": "Неверный логин или пароль"})
        return result.user

    async def authorize_user(self, user: User) -> UserResponseWithToken:
        token = create_access_token(user.id)
        return UserResponseWithToken(
            user=UserRead.model_validate(user),
            access_token=token,
        )
