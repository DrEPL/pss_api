from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime

from core.database import get_db
from core.security import (
    verify_password, hash_password,
    create_access_token, create_refresh_token, get_current_user
)
from models.user import User
from schemas.pss import UserCreate, TokenResponse, UserOut
from schemas.responses import StandardResponse

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post(
    "/register", 
    response_model=StandardResponse[UserOut], 
    status_code=201, 
    summary="Créer un compte agent",
    response_description="Les informations du nouvel utilisateur créé",
    responses={
        400: {"description": "Email déjà utilisé. Veuillez vous connecter ou utiliser une autre adresse."}
    }
)
async def register(user_data: UserCreate, db: AsyncSession = Depends(get_db)):
    """
    Inscrit un nouvel agent de voyage ou administrateur.
    
    L'email doit être unique. Le mot de passe sera hashé de façon sécurisée via Bcrypt.
    """
    # Check uniqueness
    result = await db.execute(select(User).where(User.email == user_data.email))
    if result.scalar_one_or_none():
        raise HTTPException(400, "Email déjà utilisé")

    user = User(
        email=user_data.email,
        username=user_data.username,
        hashed_password=hash_password(user_data.password),
        full_name=user_data.full_name,
        agency_code=user_data.agency_code,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    data = UserOut.model_validate(user)
    return StandardResponse(success=True, message="Utilisateur créé avec succès", data=data)


@router.post(
    "/token", 
    response_model=TokenResponse, 
    summary="Obtenir un Access Token (Login)",
    response_description="Le jeton d'accès JWT et le jeton de rafraîchissement",
    responses={
        401: {"description": "Identifiants invalides (nom d'utilisateur ou mot de passe incorrect)"},
        403: {"description": "Le compte utilisateur a été désactivé par un administrateur."}
    }
)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
):
    """
    Authentification OAuth2 (flux par mot de passe).
    
    Prend en entrée `username` et `password` via form-data (`application/x-www-form-urlencoded`).
    Retourne un `access_token` (JWT) valide pour authentifier les requêtes suivantes (via l'en-tête `Authorization: Bearer <token>`).
    """
    result = await db.execute(select(User).where(User.username == form_data.username))
    user = result.scalar_one_or_none()

    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(401, "Identifiants invalides")
    if not user.is_active:
        raise HTTPException(403, "Compte désactivé")

    user.last_login = datetime.utcnow()
    await db.commit()

    access_token = create_access_token({"sub": str(user.id), "username": user.username})
    refresh_token = create_refresh_token({"sub": str(user.id)})

    from core.config import settings
    token_data = TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
    )
    return token_data


@router.get("/me", response_model=StandardResponse[UserOut], summary="Profil utilisateur courant")
async def get_me(current_user: User = Depends(get_current_user)):
    data = UserOut.model_validate(current_user)
    return StandardResponse(success=True, message="Profil utilisateur récupéré", data=data)
