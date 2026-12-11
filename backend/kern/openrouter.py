"""How Kern names itself to OpenRouter (https://openrouter.ai/docs/app-attribution)."""
import os
from urllib.parse import urlsplit

APP_NAME = "Kern"
# OpenRouter only records an app that sends a referer, and treats that URL as the app's identity.
# The default is deliberately not any install's own address.
APP_URL = os.environ.get("KERN_APP_URL") or "http://localhost:8420"


def is_openrouter(url: str) -> bool:
    host = urlsplit(url or "").hostname or ""
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def headers(url: str) -> dict:
    """The attribution headers for a request to ``url``; none unless it goes to OpenRouter."""
    if not is_openrouter(url):
        return {}
    return {"HTTP-Referer": APP_URL, "X-OpenRouter-Title": APP_NAME, "X-Title": APP_NAME}
