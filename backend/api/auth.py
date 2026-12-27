"""Account endpoints: POST /auth/register, /auth/login, /auth/logout and GET /auth/me. Thin: the rules are in backend/services/accounts.py.

The login is an HttpOnly cookie holding a random token (see AuthSession). Every request that CHANGES something must carry an `Origin` header that is one of
CORS_ORIGINS (`require_trusted_origin`): a page on another site cannot forge a request with the user's cookie. In development the page reaches the API
through the Vite proxy, so cookie and API share one origin and CORS never has to allow credentials.

`get_auth_context` is how a route learns who is asking (401 when nobody is); `get_scope` turns that into the `Scope` every data route passes to the services.
The data routers also use `require_trusted_origin` as a router dependency."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database import get_db
from backend.schemas import CompanyOut, LoginRequest, MeOut, RegisterRequest, UserOut
from backend.services import accounts
from backend.services.scope import Scope

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def require_trusted_origin(request: Request, settings: Settings = Depends(get_settings)) -> None:
    """Refuses a request that changes data unless its Origin is one of ours. A missing Origin is refused too: every browser sends one on such requests."""
    if request.method in SAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is None or origin.rstrip("/") not in settings.cors_origin_list:
        raise HTTPException(403, "This request did not come from the DocuAgent web page.")


def get_auth_context(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> accounts.AuthContext:
    context = accounts.context_for_token(db, request.cookies.get(settings.session_cookie_name))
    if context is None:
        raise HTTPException(401, "You are not logged in.")
    return context


def get_scope(context: accounts.AuthContext = Depends(get_auth_context)) -> Scope:
    """Whose data this request may touch, taken from the login and from nowhere else. Every data route depends on it (a test walks all routes)."""
    return Scope(company_id=context.company.id, user_id=context.user.id)


def require_registration_open(settings: Settings = Depends(get_settings)) -> None:
    """First thing checked, before the body: a closed registration answers the same whatever is sent."""
    if not settings.registration_open:
        raise HTTPException(403, "Registration is closed.")


router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(require_trusted_origin)])


def _ip(request: Request) -> str:
    # The address of the direct peer. X-Forwarded-For is NOT trusted: anyone can send it, and it would let an attacker dodge the login limit.
    # Behind a reverse proxy this is the proxy's address; configure trusted proxies at deployment time.
    return request.client.host if request.client else "unknown"


def _set_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(settings.session_cookie_name, token, max_age=settings.session_days * 86400, path="/", httponly=True, samesite="lax", secure=settings.cookie_secure)


def _me(context: accounts.AuthContext) -> MeOut:
    user, company = context.user, context.company
    return MeOut(user=UserOut(id=user.id, email=user.email, display_name=user.display_name), company=CompanyOut(id=company.id, name=company.name, tax_id=company.tax_id), role=context.role)


def _raise(error: accounts.AccountError):
    raise HTTPException(status_code=error.status_code, detail=error.detail, headers=error.headers or None)


@router.post("/register", response_model=MeOut, status_code=201, dependencies=[Depends(require_registration_open)])
def register(body: RegisterRequest, request: Request, response: Response, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> MeOut:
    """Creates the user AND their company, and logs them in. Closed unless REGISTRATION_OPEN; needs the invite code when INVITE_CODE is set."""
    try:
        token, context = accounts.register(db, settings, email=body.email, password=body.password, company_name=body.company_name, company_tax_id=body.company_tax_id,
                                           display_name=body.display_name, invite_code=body.invite_code, ip=_ip(request))
    except accounts.AccountError as error:
        _raise(error)
    _set_cookie(response, settings, token)
    return _me(context)


@router.post("/login", response_model=MeOut)
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> MeOut:
    try:
        token, context = accounts.login(db, settings, email=body.email, password=body.password, ip=_ip(request))
    except accounts.AccountError as error:
        _raise(error)
    _set_cookie(response, settings, token)
    return _me(context)


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> Response:
    """Ends THIS login at once (the row is deleted, so the cookie value is worthless even if someone kept a copy) and clears the cookie."""
    accounts.logout(db, request.cookies.get(settings.session_cookie_name))
    response = Response(status_code=204)
    response.delete_cookie(settings.session_cookie_name, path="/", httponly=True, samesite="lax", secure=settings.cookie_secure)
    return response


@router.get("/me", response_model=MeOut)
def me(context: accounts.AuthContext = Depends(get_auth_context)) -> MeOut:
    return _me(context)
