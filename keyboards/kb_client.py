from aiogram.types import KeyboardButton, ReplyKeyboardMarkup


kb_client_main = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="Начать просмотр")],
        [KeyboardButton(text="Фоновый запуск")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Выберите действие из меню",
)

kb_log_in = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="По email/login"),
            KeyboardButton(text="По телефону"),
        ],
        [KeyboardButton(text="Вернуться в главное меню")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Выберите действие из меню",
)

kb_back_only = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="Вернуться в главное меню")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Введите сообщение",
)


kb_phone_confirm = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="Да, номер верный"),
            KeyboardButton(text="Нет, ввести заново"),
        ],
        [KeyboardButton(text="Вернуться в главное меню")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Подтвердите номер телефона",
)


def kb_accounts(account_labels: list[str]) -> ReplyKeyboardMarkup:
    keyboard = [[KeyboardButton(text=label)] for label in account_labels]
    keyboard.append([KeyboardButton(text="Вернуться в главное меню")])
    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        input_field_placeholder="Выберите аккаунт",
    )
