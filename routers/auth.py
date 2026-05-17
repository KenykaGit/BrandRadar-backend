from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from schemas.user import UserCreate, UserResponseWithToken
from services.user import UserService

router = APIRouter(prefix="/auth", tags=["Авторизация и аутентификация"])


def get_user_service(session: AsyncSession = Depends(db.get_session)) -> UserService:
    return UserService(session)


@router.post(
    "/register",
    response_model=UserResponseWithToken,
    status_code=status.HTTP_201_CREATED,
    summary="Регистрация нового пользователя",
)
async def register(
    data: UserCreate,
    service: UserService = Depends(get_user_service),
):
    user = await service.register(data)
    return await service.authorize_user(user)


@router.post(
    "/",
    response_model=UserResponseWithToken,
    status_code=status.HTTP_200_OK,
    summary="Аутентификация пользователя",
)
async def login(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    service: UserService = Depends(get_user_service),
):
    user = await service.authenticate_user(form_data.username, form_data.password)
    return await service.authorize_user(user)
