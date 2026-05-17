from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence
from uuid import UUID

import bcrypt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.users import User
from schemas.user import UserCreate, UserUpdate


@dataclass
class _AuthResult:
    user: User | None
    status_code: int = 200


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _hash_password(self, password: str) -> str:
        return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

    def _verify_password(self, plain: str, hashed: str) -> bool:
        return bcrypt.checkpw(plain.encode(), hashed.encode())

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    async def get_by_id(self, user_id: UUID) -> User | None:
        return await self.session.scalar(select(User).where(User.id == user_id))

    async def get_by_email(self, email: str) -> User | None:
        return await self.session.scalar(select(User).where(User.email == email))

    async def get_by_username(self, username: str) -> User | None:
        return await self.session.scalar(select(User).where(User.username == username))

    async def get_multiple(
        self,
        *,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[Sequence[User], int]:
        users = await self.session.scalars(select(User).offset(skip).limit(limit))
        total = await self.session.scalar(select(func.count()).select_from(User))
        return users.all(), total or 0

    # ------------------------------------------------------------------
    # Mutations
    # ------------------------------------------------------------------

    async def create(self, data: UserCreate) -> User:
        user = User(
            email=data.email,
            username=data.username,
            password_hash=self._hash_password(data.password),
        )
        self.session.add(user)
        await self.session.flush()
        await self.session.refresh(user)
        return user

    async def update(self, user: User, data: UserUpdate) -> User:
        # Перезагружаем пользователя в текущей сессии по id, чтобы избежать
        # InvalidRequestError когда user получен из другой сессии (get_current_user).
        managed_user = await self.session.get(User, user.id)
        if managed_user is None:
            raise ValueError(f"Пользователь с id={user.id} не найден в текущей сессии")

        fields = data.model_dump(exclude_none=True)
        if "password" in fields:
            managed_user.password_hash = self._hash_password(fields.pop("password"))
        for field, value in fields.items():
            setattr(managed_user, field, value)

        await self.session.flush()
        # Перечитываем серверные поля (updated_at, onupdate-триггеры)
        await self.session.refresh(managed_user)
        return managed_user

    async def deactivate(self, user: User) -> None:
        """Мягкое удаление — снимаем флаг is_active."""
        user.is_active = False
        await self.session.flush()

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    async def authenticate(self, username: str, password: str) -> _AuthResult:
        user = await self.get_by_username(username)
        if user and not user.is_active:
            return _AuthResult(user=None, status_code=423)
        if not user or not self._verify_password(password, user.password_hash):
            return _AuthResult(user=None, status_code=401)
        return _AuthResult(user=user)
