import logging
from typing import Any
from urllib.parse import quote

import httpx

from backend.db import get_db, get_setting

logger = logging.getLogger(__name__)


async def send_notification(
    event_type: str,
    title: str,
    message: str,
    force: bool = False,
) -> dict[str, Any]:
    cfg = get_setting("notify_config", {}) or {}
    if not force and not cfg.get("enabled", False):
        return {"sent": False, "reason": "notifications_disabled", "channels": []}

    event_toggle_map = {
        "charge_complete": "notify_charge_complete",
        "swap_complete": "notify_swap_complete",
        "low_soc": "notify_low_soc",
        "vampire_drain": "notify_vampire_drain",
        "trip_summary": "notify_trip_summary",
    }
    toggle_key = event_toggle_map.get(event_type)
    if not force and toggle_key and not cfg.get(toggle_key, False):
        return {"sent": False, "reason": f"event_{event_type}_disabled", "channels": []}

    channels_used: list[str] = []
    errors: list[str] = []

    async with httpx.AsyncClient(timeout=8.0) as client:
        # 1. Bark (iOS 极简推送)
        bark_url = (cfg.get("bark_url") or "").strip().rstrip("/")
        if bark_url:
            channels_used.append("bark")
            try:
                url = f"{bark_url}/{quote(title)}/{quote(message)}"
                resp = await client.get(url, params={"group": "FireflyMate"})
                resp.raise_for_status()
            except Exception as e:
                errors.append(f"bark: {e}")

        # 2. 企业微信群机器人 Webhook
        wecom_url = (cfg.get("wecom_webhook") or "").strip()
        if wecom_url:
            channels_used.append("wecom")
            try:
                payload = {
                    "msgtype": "markdown",
                    "markdown": {
                        "content": f"### {title}\n{message}",
                    },
                }
                resp = await client.post(wecom_url, json=payload)
                resp.raise_for_status()
            except Exception as e:
                errors.append(f"wecom: {e}")

        # 3. Server酱 (微信推送)
        sc_key = (cfg.get("serverchan_key") or "").strip()
        if sc_key:
            channels_used.append("serverchan")
            try:
                url = f"https://sctapi.ftqq.com/{sc_key}.send"
                resp = await client.post(url, data={"title": title, "desp": message})
                resp.raise_for_status()
            except Exception as e:
                errors.append(f"serverchan: {e}")

        # 4. 通用自定义 Webhook (支持飞书/钉钉/Home Assistant/Gotify 等中转)
        custom_url = (cfg.get("custom_webhook_url") or "").strip()
        if custom_url:
            channels_used.append("webhook")
            try:
                resp = await client.post(
                    custom_url,
                    json={
                        "source": "FireflyMate",
                        "event_type": event_type,
                        "title": title,
                        "message": message,
                    },
                )
                resp.raise_for_status()
            except Exception as e:
                errors.append(f"webhook: {e}")

    if not channels_used:
        return {"sent": False, "reason": "no_channel_configured", "channels": []}

    success = len(errors) == 0
    error_str = "; ".join(errors)
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO notification_logs (event_type, title, message, channels, success, error)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (event_type, title, message, ",".join(channels_used), 1 if success else 0, error_str),
        )

    if not success:
        logger.warning("Notification partial/full failure: %s", error_str)

    return {
        "sent": success,
        "channels": channels_used,
        "errors": errors,
    }
