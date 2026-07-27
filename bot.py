from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field

import telebot
from babel import Locale
from babel.numbers import get_territory_currencies
from telebot import types

from config import load_settings
from current_api import ExchangeRateError, get_rate
from database import Database

COUNTRY_CURRENCIES = {
    "россия": "RUB", "рф": "RUB", "китай": "CNY", "кнр": "CNY", "сша": "USD",
    "турция": "TRY", "япония": "JPY", "великобритания": "GBP",
    "англия": "GBP", "германия": "EUR", "франция": "EUR", "италия": "EUR",
    "испания": "EUR", "казахстан": "KZT", "узбекистан": "UZS",
    "таиланд": "THB", "оаэ": "AED", "грузия": "GEL", "армения": "AMD",
    "австралия": "AUD", "австралийский союз": "AUD",
    "южная корея": "KRW", "северная корея": "KPW",
    "белоруссия": "BYN", "молдавия": "MDL", "голландия": "EUR",
    "чехия": "CZK", "тайвань": "TWD", "вьетнам": "VND",
    "иран": "IRR", "сирия": "SYP", "лаос": "LAK", "боливия": "BOB",
    "венесуэла": "VES", "танзания": "TZS", "бруней": "BND",
}


def load_country_currencies() -> dict[str, str]:
    """Build a Russian country-name map from Babel's current CLDR data."""
    currencies = dict(COUNTRY_CURRENCIES)
    russian = Locale.parse("ru")
    for territory_code, country_name in russian.territories.items():
        if len(territory_code) != 2:
            continue
        active = get_territory_currencies(territory_code)
        if active:
            currencies[unicodedata.normalize("NFKC", country_name).casefold()] = active[0]
    return currencies


COUNTRY_CURRENCIES = load_country_currencies()


@dataclass
class Draft:
    step: str = "home"
    values: dict = field(default_factory=dict)


settings = load_settings()
bot = telebot.TeleBot(settings.telegram_bot_token)
db = Database(settings.database_path)
drafts: dict[int, Draft] = {}


def money(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ")


def currency_from(text: str) -> str | None:
    cleaned = unicodedata.normalize("NFKC", text).strip().casefold()
    if re.fullmatch(r"[a-z]{3}", cleaned):
        return cleaned.upper()

    currency = COUNTRY_CURRENCIES.get(cleaned)
    if currency:
        return currency

    # Telegram messages can contain punctuation, a flag emoji or a short
    # phrase such as "еду в Китай". Match a known country as a whole word.
    words = re.findall(r"[^\W\d_]+", cleaned, flags=re.UNICODE)
    for word in words:
        currency = COUNTRY_CURRENCIES.get(word)
        if currency:
            return currency
    return None


def main_menu():
    keyboard = types.InlineKeyboardMarkup(row_width=1)
    keyboard.add(
        types.InlineKeyboardButton("✈️ Создать новое путешествие", callback_data="newtrip"),
        types.InlineKeyboardButton("🧳 Мои путешествия", callback_data="trips"),
        types.InlineKeyboardButton("💰 Баланс", callback_data="balance"),
        types.InlineKeyboardButton("💸 Добавить расход", callback_data="add_expense"),
        types.InlineKeyboardButton("🧾 История расходов", callback_data="history"),
        types.InlineKeyboardButton("📈 Изменить курс", callback_data="setrate"),
        types.InlineKeyboardButton("🗑 Удалить путешествие", callback_data="delete_trip"),
    )
    return keyboard


def show_menu(chat_id: int, text: str = "Главное меню:"):
    bot.send_message(chat_id, text, reply_markup=main_menu())


def show_balance(chat_id: int, user_id: int):
    trip = db.active_trip(user_id)
    if not trip:
        show_menu(chat_id, "Сначала создайте путешествие.")
        return
    show_menu(chat_id, f"💰 {trip['name']}\nОстаток: {money(trip['destination_balance'])} {trip['destination_currency']} = {money(trip['home_balance'])} {trip['home_currency']}\nКурс: 1 {trip['home_currency']} = {trip['rate']:.6g} {trip['destination_currency']}")


def begin_trip(chat_id: int, user_id: int):
    drafts[user_id] = Draft()
    bot.send_message(chat_id, "Из какой страны вы отправляетесь? Можно ввести страну или код валюты, например: Россия или RUB.")


@bot.message_handler(commands=["start"])
def start(message):
    db.ensure_user(message.from_user.id)
    show_menu(message.chat.id, "Привет! Я помогу вести бюджет путешествия. Все ваши поездки хранятся отдельно от данных других пользователей.")


@bot.message_handler(commands=["newtrip"])
def newtrip(message):
    begin_trip(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["switch"])
def switch_command(message):
    show_trips(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["balance"])
def balance_command(message):
    show_balance(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["history"])
def history_command(message):
    show_history(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["setrate"])
def setrate_command(message):
    begin_rate_change(message.chat.id, message.from_user.id)


def show_trips(chat_id: int, user_id: int):
    rows = db.trips(user_id)
    if not rows:
        show_menu(chat_id, "У вас пока нет путешествий.")
        return
    active = db.active_trip(user_id)
    keyboard = types.InlineKeyboardMarkup(row_width=1)
    for trip in rows:
        mark = "✅ " if active and trip["id"] == active["id"] else ""
        keyboard.add(types.InlineKeyboardButton(f"{mark}{trip['name']} · {trip['home_currency']}/{trip['destination_currency']}", callback_data=f"switch:{trip['id']}"))
    keyboard.add(types.InlineKeyboardButton("◀️ В меню", callback_data="menu"))
    bot.send_message(chat_id, "Выберите активное путешествие:", reply_markup=keyboard)


def show_delete_trips(chat_id: int, user_id: int):
    rows = db.trips(user_id)
    if not rows:
        show_menu(chat_id, "У вас пока нет путешествий для удаления.")
        return
    keyboard = types.InlineKeyboardMarkup(row_width=1)
    for trip in rows:
        keyboard.add(
            types.InlineKeyboardButton(
                f"🗑 {trip['name']} · {trip['home_currency']}/{trip['destination_currency']}",
                callback_data=f"delete_pick:{trip['id']}",
            )
        )
    keyboard.add(types.InlineKeyboardButton("◀️ В меню", callback_data="menu"))
    bot.send_message(chat_id, "Какое путешествие удалить?", reply_markup=keyboard)


def begin_expense(chat_id: int, user_id: int):
    trip = db.active_trip(user_id)
    if not trip:
        show_menu(chat_id, "Сначала создайте или выберите путешествие.")
        return
    drafts[user_id] = Draft("expense_description", {"trip_id": trip["id"]})
    bot.send_message(
        chat_id,
        f"На что потратили деньги в путешествии «{trip['name']}»?\n"
        "Например: обед, такси или музей.",
    )


def show_history(chat_id: int, user_id: int):
    trip = db.active_trip(user_id)
    if not trip:
        show_menu(chat_id, "Сначала создайте путешествие.")
        return
    rows = db.expenses(user_id, trip["id"])
    if not rows:
        show_menu(chat_id, f"В путешествии «{trip['name']}» расходов пока нет.")
        return
    lines = [f"🧾 Последние расходы · {trip['name']}:"]
    for row in rows:
        date = row["created_at"][:10]
        lines.append(
            f"• {date} · {row['description']}: "
            f"{money(row['destination_amount'])} {trip['destination_currency']} = "
            f"{money(row['home_amount'])} {trip['home_currency']}"
        )
    show_menu(chat_id, "\n".join(lines))


def begin_rate_change(chat_id: int, user_id: int):
    trip = db.active_trip(user_id)
    if not trip:
        show_menu(chat_id, "Сначала создайте путешествие.")
        return
    drafts[user_id] = Draft("change_rate", {"trip_id": trip["id"]})
    bot.send_message(chat_id, f"Введите новый курс: сколько {trip['destination_currency']} дают за 1 {trip['home_currency']}?")


@bot.callback_query_handler(func=lambda call: True)
def callbacks(call):
    user_id, chat_id, action = call.from_user.id, call.message.chat.id, call.data
    bot.answer_callback_query(call.id)
    if action == "menu":
        drafts.pop(user_id, None)
        show_menu(chat_id)
    elif action == "newtrip": begin_trip(chat_id, user_id)
    elif action == "trips": show_trips(chat_id, user_id)
    elif action == "balance": show_balance(chat_id, user_id)
    elif action == "add_expense": begin_expense(chat_id, user_id)
    elif action == "history": show_history(chat_id, user_id)
    elif action == "setrate": begin_rate_change(chat_id, user_id)
    elif action == "delete_trip": show_delete_trips(chat_id, user_id)
    elif action.startswith("switch:"):
        if db.switch_trip(user_id, int(action.split(":")[1])): show_balance(chat_id, user_id)
        else: bot.send_message(chat_id, "Не удалось найти это путешествие.")
    elif action.startswith("delete_pick:"):
        trip_id = int(action.split(":")[1])
        trip = next((row for row in db.trips(user_id) if row["id"] == trip_id), None)
        if not trip:
            bot.send_message(chat_id, "Путешествие уже удалено.")
        else:
            keyboard = types.InlineKeyboardMarkup()
            keyboard.add(
                types.InlineKeyboardButton(
                    "✅ Да, удалить", callback_data=f"delete_confirm:{trip_id}"
                ),
                types.InlineKeyboardButton("❌ Отмена", callback_data="delete_trip"),
            )
            bot.send_message(
                chat_id,
                f"Удалить путешествие «{trip['name']}» и всю его историю расходов?",
                reply_markup=keyboard,
            )
    elif action.startswith("delete_confirm:"):
        trip_id = int(action.split(":")[1])
        if db.delete_trip(user_id, trip_id):
            drafts.pop(user_id, None)
            show_menu(chat_id, "Путешествие и его расходы удалены.")
        else:
            show_menu(chat_id, "Не удалось удалить путешествие: оно уже отсутствует.")
    elif action.startswith("rate_api:"):
        draft = drafts.get(user_id)
        if draft:
            draft.values["rate"] = float(action.split(":")[1]); draft.values["source"] = "api"; draft.step = "amount"
            bot.send_message(chat_id, f"Введите начальную сумму в {draft.values['home_currency']}.")
    elif action == "rate_manual":
        if user_id in drafts:
            drafts[user_id].step = "manual_rate"
            bot.send_message(chat_id, "Введите курс вручную: сколько единиц валюты назначения дают за 1 единицу домашней валюты?")
    elif action.startswith("expense_yes:"):
        _, trip_id, raw_amount = action.split(":")
        if db.add_expense(user_id, int(trip_id), float(raw_amount)): show_balance(chat_id, user_id)
        else: bot.send_message(chat_id, "Не удалось записать расход: возможно, сумма больше остатка или поездка уже переключена.")
    elif action == "expense_save":
        draft = drafts.get(user_id)
        if not draft or draft.step != "expense_confirm":
            show_menu(chat_id, "Этот расход уже обработан.")
        else:
            values = draft.values
            saved = db.add_expense(
                user_id,
                values["trip_id"],
                values["amount"],
                values["description"],
            )
            drafts.pop(user_id, None)
            if saved:
                show_balance(chat_id, user_id)
            else:
                show_menu(chat_id, "Не удалось записать расход: проверьте остаток поездки.")
    elif action == "expense_cancel":
        drafts.pop(user_id, None)
        show_menu(chat_id, "Расход не записан.")
    elif action == "expense_no": show_menu(chat_id, "Хорошо, расход не записан.")


def parse_positive(text: str) -> float | None:
    try:
        value = float(text.strip().replace(" ", "").replace(",", "."))
        return value if value > 0 else None
    except ValueError:
        return None


@bot.message_handler(content_types=["text"])
def text_messages(message):
    user_id, chat_id, text = message.from_user.id, message.chat.id, message.text
    draft = drafts.get(user_id)
    if draft:
        if draft.step == "expense_description":
            description = text.strip()
            if not description:
                bot.send_message(chat_id, "Напишите, на что были потрачены деньги."); return
            draft.values["description"] = description[:100]
            draft.step = "expense_amount"
            trip = db.active_trip(user_id)
            currency = trip["destination_currency"] if trip else "валюте поездки"
            bot.send_message(chat_id, f"Сколько потратили в {currency}?"); return
        if draft.step == "expense_amount":
            amount = parse_positive(text)
            if not amount:
                bot.send_message(chat_id, "Введите положительную сумму, например 25.50."); return
            draft.values["amount"] = amount
            draft.step = "expense_confirm"
            trip = db.active_trip(user_id)
            if not trip or trip["id"] != draft.values["trip_id"]:
                drafts.pop(user_id, None)
                show_menu(chat_id, "Активное путешествие изменилось. Начните добавление расхода заново."); return
            keyboard = types.InlineKeyboardMarkup()
            keyboard.add(
                types.InlineKeyboardButton("✅ Записать", callback_data="expense_save"),
                types.InlineKeyboardButton("❌ Отмена", callback_data="expense_cancel"),
            )
            bot.send_message(
                chat_id,
                f"Записать расход «{draft.values['description']}» — "
                f"{money(amount)} {trip['destination_currency']}?",
                reply_markup=keyboard,
            ); return
        if draft.step == "home":
            currency = currency_from(text)
            if not currency: bot.send_message(chat_id, "Не узнал страну. Введите код валюты из трёх букв, например RUB."); return
            draft.values["home_currency"] = currency; draft.values["home_name"] = text.strip(); draft.step = "destination"
            bot.send_message(chat_id, "В какую страну вы едете? Можно ввести страну или код валюты."); return
        if draft.step == "destination":
            currency = currency_from(text)
            if not currency: bot.send_message(chat_id, "Не узнал страну. Введите код валюты, например CNY."); return
            if currency == draft.values["home_currency"]: bot.send_message(chat_id, "Валюты отправления и назначения должны отличаться."); return
            draft.values.update(destination_currency=currency, name=text.strip().title())
            try:
                rate = get_rate(settings.exchangerate_api_key, draft.values["home_currency"], currency)
                keyboard = types.InlineKeyboardMarkup()
                keyboard.add(types.InlineKeyboardButton("✅ Подходит", callback_data=f"rate_api:{rate}"), types.InlineKeyboardButton("✏️ Ввести свой", callback_data="rate_manual"))
                bot.send_message(chat_id, f"Текущий курс API: 1 {draft.values['home_currency']} = {rate:.6g} {currency}. Подходит?", reply_markup=keyboard)
            except ExchangeRateError as exc:
                draft.step = "manual_rate"
                bot.send_message(chat_id, f"Не удалось получить курс: {exc}\nВведите курс вручную, чтобы продолжить.")
            return
        if draft.step in {"manual_rate", "change_rate"}:
            value = parse_positive(text)
            if not value: bot.send_message(chat_id, "Введите положительное число, например 12.8."); return
            if draft.step == "change_rate":
                db.update_rate(user_id, draft.values["trip_id"], value); drafts.pop(user_id, None); show_balance(chat_id, user_id); return
            draft.values.update(rate=value, source="manual"); draft.step = "amount"
            bot.send_message(chat_id, f"Введите начальную сумму в {draft.values['home_currency']}."); return
        if draft.step == "amount":
            amount = parse_positive(text)
            if not amount: bot.send_message(chat_id, "Введите положительную начальную сумму."); return
            values = draft.values
            db.create_trip(user_id, values["name"], values["home_currency"], values["destination_currency"], values["rate"], values["source"], amount)
            drafts.pop(user_id, None); show_balance(chat_id, user_id); return

    amount = parse_positive(text)
    trip = db.active_trip(user_id)
    if amount and trip:
        home_amount = amount / trip["rate"]
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(types.InlineKeyboardButton("✅ Да", callback_data=f"expense_yes:{trip['id']}:{amount}"), types.InlineKeyboardButton("❌ Нет", callback_data="expense_no"))
        bot.send_message(chat_id, f"{money(amount)} {trip['destination_currency']} = {money(home_amount)} {trip['home_currency']}\nУчесть как расход?", reply_markup=keyboard)
    elif amount:
        show_menu(chat_id, "Сначала создайте путешествие, затем я смогу учитывать расходы.")
    else:
        bot.send_message(chat_id, "Я ожидаю сумму числом или выбор кнопки в меню 🙂", reply_markup=main_menu())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.info("Бот запущен")
    bot.infinity_polling(skip_pending=True, timeout=30)
