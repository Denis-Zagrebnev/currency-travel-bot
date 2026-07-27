import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    exchangerate_api_key: str
    database_path: str = "currency_travel_bot.db"


def load_settings() -> Settings:
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    api_key = os.getenv("EXCHANGERATE_API_KEY", "").strip()
    missing = [name for name, value in (("TELEGRAM_BOT_TOKEN", token), ("EXCHANGERATE_API_KEY", api_key)) if not value]
    if missing:
        raise RuntimeError(f"Заполните в .env: {', '.join(missing)}")
    return Settings(token, api_key, os.getenv("DATABASE_PATH", "currency_travel_bot.db"))
