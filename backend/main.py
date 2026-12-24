import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import STATIC_DIR
from backend.db import init_db
from backend.routers import analytics, charges, settings, trips, vehicle
from backend.security import (
    ensure_access_token,
    is_token_configured,
    verify_token,
    write_token_file,
)
from backend.services.collector import collector

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)

# 需要鉴权的接口前缀：凡 /api/v1/ 下的接口一律走访问令牌闸门
# （其中 Stash 推送接口还额外用 X-Sync-Token 校验一次，两者是同一个令牌）。
PROTECTED_PREFIX = "/api/v1/"
# Stash 脚本文件本身不含任何密钥（密钥通过 argument 传递），允许手机端直接拉取。
PUBLIC_SCRIPT_PATHS = {
    "/api/v1/settings/stash-script.js",
    "/api/v1/settings/stash-charge-script.js",
    "/api/v1/settings/stash-charge-body-script.js",
}
# 公开接口：健康检查
PUBLIC_PATHS = {"/api/health"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    token = ensure_access_token()
    token_path = write_token_file(token)
    if is_token_configured():
        logger.warning("=" * 68)
        logger.warning("FireflyMate 已启用访问令牌保护，所有管理接口都需要令牌。")
        logger.warning("令牌文件: %s", token_path or "(写入失败，请用环境变量 FIREFLYMATE_ACCESS_TOKEN 指定)")
        logger.warning("Stash 覆写链接需带令牌参数，请在「系统设置 → 访问安全」查看。")
        logger.warning("=" * 68)
    else:  # pragma: no cover - ensure_access_token 会保证有值
        logger.error("访问令牌初始化失败，管理接口将全部拒绝访问")
    collector.start()
    yield
    await collector.stop()


app = FastAPI(
    title="FireflyMate",
    description="蔚来萤火虫 (firefly) 私有化车联网记录与能耗分析中心",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS：默认关闭跨域访问。
# 同源部署（SPA 由本服务直接托管）完全不需要 CORS；
# 之前的 allow_origins=["*"] + allow_credentials=True 会让任意网页都能跨域读取数据。
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],       # 不允许任何跨域来源
    allow_credentials=False,
    allow_methods=[],
    allow_headers=[],
    expose_headers=[],
)


@app.middleware("http")
async def auth_gate(request: Request, call_next):
    """访问令牌闸门：未携带有效令牌的请求一律拒绝。

    令牌来源（任一有效即可）：
      - 请求头 X-Access-Token（浏览器端）
      - 请求头 X-Sync-Token（Stash 推送）
      - 请求头 X-Webhook-Token（通用 webhook 接入）
      - 查询参数 token（Stash 拉取覆写文件时无法自定义请求头）
    """
    path = request.url.path
    if path in PUBLIC_PATHS or path in PUBLIC_SCRIPT_PATHS:
        return await call_next(request)
    if not path.startswith(PROTECTED_PREFIX):
        return await call_next(request)

    candidates = [
        request.headers.get("x-access-token") or "",
        request.headers.get("x-sync-token") or "",
        request.headers.get("x-webhook-token") or "",
        request.query_params.get("token") or "",
    ]
    if not any(verify_token(c) for c in candidates if c):
        return JSONResponse(
            status_code=401,
            content={"detail": "需要有效的访问令牌（X-Access-Token / X-Sync-Token / ?token=）"},
        )
    return await call_next(request)


app.include_router(vehicle.router)
app.include_router(trips.router)
app.include_router(charges.router)
app.include_router(analytics.router)
app.include_router(settings.router)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "adapter": collector.get_active_adapter_name(),
        "last_poll_at": collector.last_poll_at,
        "last_error": collector.last_error,
        "auth_required": True,
    }


if STATIC_DIR.exists() and (STATIC_DIR / "index.html").exists():
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    from backend.security import resolve_within

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        """SPA 兜底路由。

        安全要点：full_path 会被拼进 STATIC_DIR，必须解析后确认仍在 STATIC_DIR 之内，
        否则 /..%2f..%2fdata%2ffireflymate.db 这类路径穿越会直接下载整个数据库。
        """
        if full_path:
            target = resolve_within(STATIC_DIR, full_path)
            if target is not None and target.is_file():
                return FileResponse(str(target))
        return FileResponse(str(STATIC_DIR / "index.html"))
