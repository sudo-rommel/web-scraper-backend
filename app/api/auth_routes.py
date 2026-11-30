from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.security import (
    create_access_token,
    get_current_user,
    get_permissions_for_role,
    hash_password,
    require_roles,
    verify_password,
)
from app.db.database import get_db
from app.models.models import User, UserRole
from app.schemas.schemas import (
    LoginRequest,
    LoginResponse,
    UserCreateRequest,
    UserPreferencesUpdate,
    UserResponse,
    UserRoleUpdateRequest,
)

auth_router = APIRouter()

VALID_ROLES = {r.value for r in UserRole}


def _serialize_user(user: User) -> dict:
    role_upper = (user.role or UserRole.VIEWER.value).upper()
    return {
        "user_id": user.user_id,
        "username": user.username,
        "email": user.email,
        "full_name": user.full_name,
        "role": role_upper,
        "is_active": user.is_active,
        "telegram_chat_id": user.telegram_chat_id,
        "email_digest_mode": user.email_digest_mode or "IMMEDIATE",
        "last_login_at": user.last_login_at,
        "created_at": user.created_at,
        "permissions": get_permissions_for_role(role_upper),
    }


@auth_router.post("/auth/login", response_model=LoginResponse, summary="Iniciar sesión con credenciales de tabla users")
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    identifier = payload.username.strip().lower()
    result = await db.execute(
        select(User).where(or_(User.username.ilike(identifier), User.email.ilike(identifier)))
    )
    user = result.scalars().first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario o contraseña incorrectos.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Esta cuenta se encuentra desactivada. Contacta al administrador.",
        )

    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(user)

    token = create_access_token(user_id=user.user_id, username=user.username, role=user.role)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": _serialize_user(user),
    }


@auth_router.get("/auth/me", response_model=UserResponse, summary="Obtener perfil y permisos reales desde BD")
async def get_me(current_user: User = Depends(get_current_user)):
    return _serialize_user(current_user)


@auth_router.patch("/auth/preferences", response_model=UserResponse, summary="Actualizar preferencias de notificación del usuario")
async def update_my_preferences(
    prefs: UserPreferencesUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if prefs.telegram_chat_id is not None:
        current_user.telegram_chat_id = prefs.telegram_chat_id.strip() or None
    if prefs.email_digest_mode is not None:
        mode = prefs.email_digest_mode.upper()
        if mode not in {"IMMEDIATE", "DAILY_DIGEST"}:
            raise HTTPException(status_code=400, detail="email_digest_mode debe ser IMMEDIATE o DAILY_DIGEST")
        current_user.email_digest_mode = mode
    if prefs.full_name is not None:
        current_user.full_name = prefs.full_name.strip() or None

    await db.commit()
    await db.refresh(current_user)
    return _serialize_user(current_user)


# ==========================================
# ADMINISTRACIÓN DE USUARIOS Y ROLES (SOLO ADMIN)
# ==========================================
@auth_router.get(
    "/users",
    response_model=List[UserResponse],
    summary="Listar usuarios y roles registrados (Solo ADMIN)",
)
async def list_users(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    result = await db.execute(select(User).order_by(User.user_id))
    return [_serialize_user(u) for u in result.scalars().all()]


@auth_router.post(
    "/users",
    response_model=UserResponse,
    status_code=201,
    summary="Crear nuevo usuario con rol asignado (Solo ADMIN)",
)
async def create_user(
    payload: UserCreateRequest,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    role_upper = payload.role.upper()
    if role_upper not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Rol inválido. Roles permitidos: {', '.join(sorted(VALID_ROLES))}")

    existing = await db.execute(
        select(User).where(or_(User.username.ilike(payload.username.strip()), User.email.ilike(payload.email.strip())))
    )
    if existing.scalars().first():
        raise HTTPException(status_code=400, detail="Ya existe un usuario con ese nombre de usuario o correo.")

    new_user = User(
        username=payload.username.strip().lower(),
        email=payload.email.strip().lower(),
        full_name=(payload.full_name or "").strip() or None,
        password_hash=hash_password(payload.password),
        role=role_upper,
        is_active=True,
        telegram_chat_id=(payload.telegram_chat_id or "").strip() or None,
        email_digest_mode=payload.email_digest_mode.upper() if payload.email_digest_mode else "IMMEDIATE",
    )
    db.add(new_user)
    await db.commit()
    await db.refresh(new_user)
    return _serialize_user(new_user)


@auth_router.patch(
    "/users/{user_id}/role",
    response_model=UserResponse,
    summary="Cambiar rol de un usuario en tiempo real (Solo ADMIN)",
)
async def update_user_role(
    user_id: int,
    payload: UserRoleUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    role_upper = payload.role.upper()
    if role_upper not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Rol inválido. Usa: {', '.join(sorted(VALID_ROLES))}")

    result = await db.execute(select(User).where(User.user_id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    if user.user_id == current_user.user_id and role_upper != UserRole.ADMIN.value:
        raise HTTPException(status_code=400, detail="No puedes degradar tu propio rol de ADMIN activo.")

    user.role = role_upper
    await db.commit()
    await db.refresh(user)
    return _serialize_user(user)


@auth_router.patch(
    "/users/{user_id}/status",
    response_model=UserResponse,
    summary="Activar o desactivar cuenta de usuario (Solo ADMIN)",
)
async def toggle_user_status(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    result = await db.execute(select(User).where(User.user_id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    if user.user_id == current_user.user_id:
        raise HTTPException(status_code=400, detail="No puedes desactivar tu propia sesión de administrador.")

    user.is_active = not user.is_active
    await db.commit()
    await db.refresh(user)
    return _serialize_user(user)


@auth_router.delete(
    "/users/{user_id}",
    summary="Eliminar usuario (Solo ADMIN)",
)
async def delete_user(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    if user_id == current_user.user_id:
        raise HTTPException(status_code=400, detail="No puedes eliminar tu propio usuario.")
    result = await db.execute(select(User).where(User.user_id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    await db.delete(user)
    await db.commit()
    return {"message": f"Usuario '{user.username}' eliminado exitosamente."}
