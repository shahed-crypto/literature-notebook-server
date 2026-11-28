"""SMS sending. Plug in any HTTP-GET gateway via SMS_HTTP_URL."""
import logging
from urllib.parse import quote

import httpx

from . import config

log = logging.getLogger("sms")


def send_sms(mobile: str, message: str) -> bool:
    if not config.SMS_HTTP_URL:
        log.warning("SMS_HTTP_URL not set. Would send to %s: %s", mobile, message)
        return config.DEV_MODE
    to = "88" + mobile if mobile.startswith("01") else mobile
    url = config.SMS_HTTP_URL.replace("{to}", quote(to)).replace("{message}", quote(message))
    try:
        r = httpx.get(url, timeout=15)
        ok = r.status_code < 400
        if not ok:
            log.error("SMS gateway error %s: %s", r.status_code, r.text[:300])
        return ok
    except httpx.HTTPError as e:
        log.error("SMS gateway unreachable: %s", e)
        return False
