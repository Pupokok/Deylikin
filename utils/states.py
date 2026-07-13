from aiogram.fsm.state import State, StatesGroup


class LogState(StatesGroup):
    view = State()
    busy = State()

    login = State()
    email = State()
    code = State()
    passw = State()

    phone = State()
    phone_confirm = State()
    phone_wait = State()
    phone_captcha = State()
    passw_phone = State()
    code_ph = State()
    account_select = State()
    profile_pin = State()
