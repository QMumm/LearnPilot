"""Browser authentication; account creation is administrator-only."""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import auth
from ..config import get_settings

router = APIRouter(prefix="/auth")


class LoginIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


def _user(request: Request, *, admin: bool = False) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(401, "请先登录")
    if admin and not user["is_admin"]:
        raise HTTPException(403, "需要管理员权限")
    return user


@router.get("/status")
def status() -> dict:
    return {"enabled": get_settings().auth_enabled}


@router.get("/capacity")
def capacity(request: Request) -> dict:
    _user(request, admin=True)
    from ..capacity import operational_health
    from ..services.history_cache import history_cache
    from ..services.jobs import runner
    from ..services.llm.budget import model_budget
    from ..services.ocr import ocr_queue

    workers = runner.snapshot()
    stats = request.app.state.capacity.snapshot()
    resources = request.app.state.runtime_metrics.snapshot()
    health = operational_health(workers, history=stats["history_reads"], resources=resources)
    return {**stats, "workers": workers, "model": model_budget.snapshot(), "resources": resources,
            "history_cache": history_cache.snapshot(), "ocr": ocr_queue.snapshot(), "health": health,
            "account_jobs": runner.account_timings(),
            "account_requests": model_budget.activity.snapshot()}


@router.post("/login")
def login(payload: LoginIn, request: Request, response: Response) -> dict:
    if not get_settings().auth_enabled:
        raise HTTPException(404, "未启用账号登录")
    user, token = auth.login(payload.username, payload.password, request.client.host if request.client else "unknown")
    response.set_cookie(auth.COOKIE_NAME, token, max_age=get_settings().auth_session_hours * 3600,
                        secure=get_settings().auth_cookie_secure, httponly=True, samesite="strict", path="/")
    return user


@router.get("/me")
def me(request: Request) -> dict:
    return auth.user_out(_user(request))


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    _user(request)
    auth.logout(request.cookies.get(auth.COOKIE_NAME))
    response.delete_cookie(auth.COOKIE_NAME, path="/", secure=get_settings().auth_cookie_secure, httponly=True, samesite="strict")


@router.put("/password", status_code=204)
def password(payload: PasswordIn, request: Request, response: Response) -> None:
    auth.change_password(_user(request)["id"], payload.current_password, payload.new_password)
    response.delete_cookie(auth.COOKIE_NAME, path="/", secure=get_settings().auth_cookie_secure, httponly=True, samesite="strict")


@router.get("/users")
def users(request: Request) -> list[dict]:
    _user(request, admin=True)
    with auth.control_db() as connection:
        return [auth.user_out(row) for row in connection.execute("SELECT * FROM users ORDER BY created_at, username")]


@router.post("/users", status_code=201)
def create_user(payload: LoginIn, request: Request) -> dict:
    _user(request, admin=True)
    return auth.create_user(payload.username, payload.password)


@router.post("/users/{user_id}/disable")
def disable(user_id: str, request: Request) -> dict:
    return auth.disable_user(user_id, _user(request, admin=True)["id"])
