"""
FireflyMate 安全基础设施。

集中管理三件事：
  1. 访问令牌（webhook_token）的读取、校验与脱敏；
  2. 出站请求的主机白名单（防 SSRF）；
  3. 静态资源路径安全（防目录穿越）。

设计原则：**失败关闭（fail closed）**——
令牌缺失、为空或未配置时，一律拒绝，而不是放行。
"""

from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path
from typing import Any, Iterable, Optional

from backend.db import get_setting, set_setting

# ---------------------------------------------------------------- 令牌

TOKEN_MIN_LENGTH = 16
DEFAULT_TOKEN_PLACEHOLDER = "firefly-secret-token-change-me"

# 会在设置接口返回体里出现的敏感字段名（小写比较）
SENSITIVE_FIELD_NAMES = {
    "authorization",
    "bearer",
    "token",
    "webhook_token",
    "bark_url",
    "wecom_webhook",
    "serverchan_key",
    "custom_webhook_url",
    "amap_key",
    "tencent_key",
    "tencent_sk",
    "password",
    "secret",
    "api_key",
    "access_key",
}


def get_access_token() -> str:
    """取当前访问令牌（未配置时返回空串）。

    环境变量 FIREFLYMATE_ACCESS_TOKEN 优先级最高，便于容器编排时注入固定密钥。
    """
    env_token = os.getenv("FIREFLYMATE_ACCESS_TOKEN", "").strip()
    if env_token:
        return env_token
    return str(get_setting("webhook_token", "") or "").strip()


def ensure_access_token() -> str:
    """取令牌；若为空或仍是历史默认占位值，则生成一个随机强令牌并落库。

    历史默认占位值 "firefly-secret-token-change-me" 是公开的，任何知道项目的人
    都能猜到，因此必须强制轮换。
    """
    env_token = os.getenv("FIREFLYMATE_ACCESS_TOKEN", "").strip()
    if env_token:
        return env_token
    current = get_access_token()
    if current and current != DEFAULT_TOKEN_PLACEHOLDER and len(current) >= TOKEN_MIN_LENGTH:
        return current
    new_token = secrets.token_urlsafe(32)
    set_setting("webhook_token", new_token)
    return new_token


def generate_access_token() -> str:
    """强制轮换访问令牌并返回新值。"""
    new_token = secrets.token_urlsafe(32)
    set_setting("webhook_token", new_token)
    return new_token


def verify_token(candidate: Optional[str]) -> bool:
    """常量时间比较令牌。空令牌一律拒绝（失败关闭）。"""
    expected = get_access_token()
    if not expected or expected == DEFAULT_TOKEN_PLACEHOLDER:
        return False
    if not candidate:
        return False
    return hmac.compare_digest(str(candidate).strip(), expected)


def is_token_configured() -> bool:
    """令牌是否处于「可用」状态（非空且非默认占位值）。"""
    current = get_access_token()
    return bool(current and current != DEFAULT_TOKEN_PLACEHOLDER and len(current) >= TOKEN_MIN_LENGTH)


def write_token_file(token: str) -> Optional[Path]:
    """把令牌写入数据目录（0600），方便在 NAS 文件管理器里查看。

    这是给「需要把令牌交给 Stash / 手机」的用户准备的取用入口，
    文件权限设为仅属主可读写。
    """
    try:
        from backend.config import DATA_DIR

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        path = Path(DATA_DIR) / "access_token.txt"
        path.write_text(token + "\n", encoding="utf-8")
        os.chmod(path, 0o600)
        return path
    except Exception:
        return None


def mask_secret(value: Optional[str], keep: int = 4) -> str:
    """把敏感值脱敏成 ****abcd 形式（保留末尾少量字符便于辨认）。"""
    if not value:
        return ""
    text = str(value)
    if len(text) <= keep:
        return "*" * len(text)
    return "*" * min(len(text) - keep, 12) + text[-keep:]


def mask_authorization(value: Optional[str]) -> str:
    """Bearer 凭证脱敏：只保留 Bearer 前缀与末尾 4 位。"""
    if not value:
        return ""
    text = str(value).strip()
    prefix = "Bearer " if text.lower().startswith("bearer ") else ""
    return f"{prefix}{mask_secret(text[len(prefix):])}"


def redact_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """对设置字典做递归脱敏：隐藏所有敏感字段的明文。"""
    redacted: dict[str, Any] = {}
    for key, value in settings.items():
        if isinstance(value, dict):
            redacted[key] = redact_settings(value)
        elif isinstance(value, str) and key.lower() in SENSITIVE_FIELD_NAMES:
            if key.lower() == "authorization":
                redacted[key] = mask_authorization(value)
            else:
                redacted[key] = mask_secret(value)
        elif isinstance(value, list):
            redacted[key] = [
                redact_settings(v) if isinstance(v, dict) else v for v in value
            ]
        else:
            redacted[key] = value
    return redacted


def is_masked_value(candidate: Optional[str], real: Optional[str], kind: str = "secret") -> bool:
    """判断前端回传的字符串是否就是服务端给出的掩码值。

    前端读设置时会拿到脱敏串（如 ****abcd）。如果用户没改这个字段就直接保存，
    服务端应当识别出「这是掩码而非新值」，从而保留真实密钥不被掩码覆盖。
    """
    if candidate is None or real is None:
        return False
    if not str(candidate).strip():
        return False
    masked = mask_authorization(real) if kind == "authorization" else mask_secret(real)
    return bool(masked) and str(candidate) == masked


def preserve_secret(
    existing: Optional[str],
    incoming: Optional[str],
    kind: str = "secret",
) -> str:
    """合并「前端回传的敏感字段」：等于服务端掩码时保留旧值，否则采用新值。

    为什么必须这样合并
    ------------------
    `GET /api/v1/settings` 返回的是脱敏串。前端把整份设置放进表单，用户只要改了
    别的字段（例如车辆昵称）就会把包括敏感字段在内的整份表单提交回来。
    若不做识别，掩码会直接覆盖真实密钥——访问令牌被写成 `************abcd`
    会导致所有接口 401（一次「保存昵称」就锁死控制台），推送地址被写成掩码
    会让通知永久失效。

    传空字符串表示「主动清空」，这里会原样返回空串，由调用方决定是否允许清空。
    """
    old_value = "" if existing is None else str(existing)
    new_value = "" if incoming is None else str(incoming).strip()
    if new_value and old_value and is_masked_value(new_value, old_value, kind):
        return old_value
    return new_value


# ---------------------------------------------------------------- 出站主机白名单（防 SSRF）

# 仅允许访问官方（蔚来/萤火虫）接口域名。
# 注意：这同时也限制了「自定义 HTTP 适配器」以外的所有出站请求，
# 防止 NAS 被当作跳板去访问内网地址。
OFFICIAL_API_HOSTS = frozenset({
    "icar.firefly.com.cn",
    "app.firefly.com.cn",
    "gateway-front-external.nio.com",
    "gateway-front-external.nio.cn",
})


def allowed_upstream_hosts() -> frozenset[str]:
    """返回允许出站的主机集合，可用环境变量 FIREFLYMATE_ALLOWED_HOSTS 追加。"""
    extra = os.getenv("FIREFLYMATE_ALLOWED_HOSTS", "").strip()
    if not extra:
        return OFFICIAL_API_HOSTS
    hosts = set(OFFICIAL_API_HOSTS)
    for item in extra.split(","):
        host = item.strip().lower()
        if host:
            hosts.add(host)
    return frozenset(hosts)


def is_allowed_upstream_host(host: Optional[str]) -> bool:
    if not host:
        return False
    return host.strip().lower() in allowed_upstream_hosts()


# ---------------------------------------------------------------- 静态资源路径安全


def resolve_within(base_dir: Path, relative_path: str) -> Optional[Path]:
    """把相对路径安全地解析到 base_dir 之内。

    两道防线：
      1. 显式拒绝含编码分隔符（%2f / %5c）或「..」的路径——
         不同服务器对 URL 编码的处理不一致，不能只依赖上游已解码；
      2. 解析（并解符号链接）后再确认仍在 base_dir 之内。
    任一不满足即返回 None。
    """
    if not relative_path:
        return None
    lowered = relative_path.lower()
    # 编码后的路径分隔符与反斜杠
    if "%2f" in lowered or "%5c" in lowered or "%2e" in lowered:
        return None
    if "\\" in relative_path or "\x00" in relative_path:
        return None
    # 路径分段中出现 ..
    parts = relative_path.split("/")
    if any(part == ".." for part in parts):
        return None
    try:
        base = base_dir.resolve()
        candidate = (base / relative_path).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate


def is_path_within(base_dir: Path, target: Path) -> bool:
    """判断 target 是否位于 base_dir 之内。"""
    try:
        base = base_dir.resolve()
        resolved = target.resolve()
        resolved.relative_to(base)
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def constant_time_equals(a: Optional[str], b: Optional[str]) -> bool:
    """常量时间字符串比较（两者都为空时返回 False）。"""
    if not a or not b:
        return False
    return hmac.compare_digest(str(a), str(b))


def iter_sensitive_paths(values: Iterable[str]) -> list[str]:
    """过滤出疑似敏感路径片段（用于日志脱敏）。"""
    markers = ("authorization", "token", "secret", "password")
    return [v for v in values if any(m in v.lower() for m in markers)]
