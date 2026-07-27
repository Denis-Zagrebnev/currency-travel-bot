"""Клиент exchangerate.host с единообразными ошибками и таймаутами."""

from __future__ import annotations

from typing import Any, Iterable

import requests

API_BASE_URL = "https://api.exchangerate.host"


class ExchangeRateError(RuntimeError):
    pass


def _request(endpoint: str, api_key: str, **params: Any) -> dict[str, Any]:
    if not api_key:
        raise ExchangeRateError("Не задан EXCHANGERATE_API_KEY.")
    try:
        response = requests.get(
            f"{API_BASE_URL}/{endpoint}",
            params={"access_key": api_key, **params},
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as exc:
        raise ExchangeRateError("Сервис курсов временно недоступен.") from exc
    except ValueError as exc:
        raise ExchangeRateError("Сервис курсов вернул некорректный ответ.") from exc

    if not isinstance(data, dict):
        raise ExchangeRateError("Сервис курсов вернул неожиданный ответ.")
    if data.get("success") is False or data.get("error"):
        error = data.get("error") or {}
        message = error.get("info") or error.get("message") or "API отклонил запрос."
        raise ExchangeRateError(str(message))
    return data


def get_live_rates(api_key: str, source: str = "USD", currencies: Iterable[str] = ("EUR", "GBP", "JPY")) -> dict[str, float]:
    source = source.upper()
    targets = [item.upper() for item in currencies]
    data = _request("live", api_key, source=source, currencies=",".join(targets))
    quotes = data.get("quotes")
    if not isinstance(quotes, dict):
        raise ExchangeRateError("В ответе API нет котировок.")
    return {target: float(quotes[f"{source}{target}"]) for target in targets if f"{source}{target}" in quotes}


def get_latest_rates(api_key: str, base: str = "USD", symbols: Iterable[str] = ("EUR", "GBP", "JPY")) -> dict[str, float]:
    targets = [item.upper() for item in symbols]
    data = _request("latest", api_key, base=base.upper(), symbols=",".join(targets))
    rates = data.get("rates")
    if not isinstance(rates, dict):
        raise ExchangeRateError("В ответе API нет курсов.")
    return {code: float(value) for code, value in rates.items() if code in targets}


def convert_currency(api_key: str, amount: float, from_currency: str, to_currency: str) -> dict[str, Any]:
    if amount < 0:
        raise ValueError("Сумма не может быть отрицательной.")
    return _request(
        "convert",
        api_key,
        **{"from": from_currency.upper(), "to": to_currency.upper(), "amount": amount},
    )


def get_rate(api_key: str, from_currency: str, to_currency: str) -> float:
    data = convert_currency(api_key, 1, from_currency, to_currency)
    result = data.get("result")
    if result is None:
        result = (data.get("info") or {}).get("quote")
    try:
        rate = float(result)
    except (TypeError, ValueError) as exc:
        raise ExchangeRateError("В ответе API нет результата конвертации.") from exc
    if rate <= 0:
        raise ExchangeRateError("API вернул некорректный курс.")
    return rate
