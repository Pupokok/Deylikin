import asyncio

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import FSInputFile, Message

import kin
from keyboards.kb_client import kb_accounts, kb_back_only, kb_client_main, kb_log_in, kb_phone_confirm
from utils.states import LogState


router = Router()
ACTIVE_DRIVERS: dict[int, object] = {}


def normalize_digits(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def normalize_phone_for_login(text: str) -> str | None:
    digits = normalize_digits(text)
    if len(digits) == 11 and digits.startswith(("7", "8")):
        digits = digits[1:]
    if len(digits) != 10:
        return None
    return digits


def format_phone_for_display(phone_digits: str) -> str:
    return f"+7 {phone_digits[0:3]} {phone_digits[3:6]}-{phone_digits[6:8]}-{phone_digits[8:10]}"


def looks_like_phone(text: str) -> bool:
    return normalize_phone_for_login(text) is not None


def looks_like_pin(text: str) -> bool:
    return len(normalize_digits(text)) == 4


def looks_like_phone_code(text: str) -> bool:
    return len(normalize_digits(text)) == 6


def is_phone_confirmation_text(text: str) -> bool:
    return text == "Да, номер верный"


def store_driver(user_id: int, driver):
    ACTIVE_DRIVERS[user_id] = driver


async def release_driver(user_id: int):
    driver = ACTIVE_DRIVERS.pop(user_id, None)
    if driver is None:
        return
    try:
        await asyncio.to_thread(driver.quit)
    except Exception:
        pass


async def safe_edit_or_answer(progress_message: Message, fallback_message: Message, text: str):
    try:
        await progress_message.edit_text(text)
    except TelegramBadRequest:
        await fallback_message.answer(text, reply_markup=kb_back_only)


async def send_account_selection(message: Message, state: FSMContext, driver) -> bool:
    accounts = await asyncio.to_thread(kin.extract_accounts, driver)
    if not accounts:
        await message.answer("Не удалось получить список аккаунтов")
        return False

    await state.update_data(accounts=accounts)
    await message.answer(
        "Сейчас выбираем именно Яндекс-аккаунт, не профиль Кинопоиска.\n\nВыберите аккаунт",
        reply_markup=kb_accounts([account["label"] for account in accounts]),
    )
    await state.set_state(LogState.account_select)
    return True


async def send_captcha_screenshot(message: Message, driver):
    screenshot_path = await asyncio.to_thread(kin.save_browser_screenshot, driver, "yandex_captcha")
    await message.answer(
        "Яндекс попросил фразу с картинки из-за частых попыток.",
        reply_markup=kb_back_only,
    )
    await message.answer_photo(
        FSInputFile(screenshot_path),
        caption=(
            "Можно просто отправить мне фразу сообщением, и я введу ее в браузер сам. "
            "Если введешь вручную в браузере, отправь `готово`."
        ),
    )


async def process_phone_next_step(message: Message, state: FSMContext, driver, next_step: str | None) -> bool:
    if next_step == "password":
        await message.answer("Введите пароль", reply_markup=kb_back_only)
        await state.set_state(LogState.passw_phone)
        return True

    if next_step == "code":
        await message.answer("Введите код подтверждения", reply_markup=kb_back_only)
        await state.set_state(LogState.code_ph)
        return True

    if next_step == "account_select":
        return await send_account_selection(message, state, driver)

    if next_step == "profile_pin":
        await message.answer(
            "Вход в Яндекс-аккаунт уже выполнен. Теперь это шаг профиля Кинопоиска.\n\nВведите PIN-код профиля Кинопоиска",
            reply_markup=kb_back_only,
        )
        await state.set_state(LogState.profile_pin)
        return True

    if next_step == "profile_pin_setup":
        await release_driver(message.from_user.id)
        await state.clear()
        await message.answer(
            "Для этого профиля Кинопоиска сначала нужно вручную установить PIN-код в браузере. "
            "Я закрыл браузерную сессию. Сначала настройте PIN, потом запустите вход еще раз.",
            reply_markup=kb_client_main,
        )
        return True

    if next_step == "image_captcha":
        await send_captcha_screenshot(message, driver)
        await state.set_state(LogState.phone_captcha)
        return True

    if next_step == "watch":
        await state.clear()
        await message.answer("Просмотр фильма начался", reply_markup=kb_client_main)
        return True

    if next_step == "subscription_required":
        await state.clear()
        await message.answer(
            "Вход выполнен, но на этом аккаунте нет активной подписки для просмотра. "
            "На странице доступна кнопка «Подключить и смотреть».",
            reply_markup=kb_client_main,
        )
        return True

    return False


async def process_account_next_step(message: Message, state: FSMContext, driver, next_step: str | None) -> bool:
    if next_step == "code":
        await message.answer(
            "Для входа в этот аккаунт Яндекс отправил новый код на телефон. Введите код подтверждения.",
            reply_markup=kb_back_only,
        )
        await state.set_state(LogState.code_ph)
        return True
    return await process_phone_next_step(message, state, driver, next_step)


@router.message(CommandStart())
async def start(message: Message):
    await message.answer(
        f"Привет! {message.from_user.first_name}\n\n"
        "Это бот для запуска просмотра фильма.\n"
        "Отправь ссылку, а дальше я помогу пройти шаги входа.",
        reply_markup=kb_client_main,
    )


@router.message(F.text == "Вернуться в главное меню")
async def cancel_main(message: Message, state: FSMContext):
    await release_driver(message.from_user.id)
    await state.clear()
    await message.answer("Вы в главном меню", reply_markup=kb_client_main)


@router.message(F.text == "Начать просмотр")
async def start_view(message: Message, state: FSMContext):
    await state.set_state(LogState.view)
    await message.answer("Отправьте ссылку на фильм или серию сериала")


@router.message(LogState.view)
async def view(message: Message, state: FSMContext):
    await release_driver(message.from_user.id)
    await message.answer(
        "Ссылка получена. Выберите, как войти:",
        reply_markup=kb_log_in,
    )
    await state.update_data(url_mes=message.text)
    await state.set_state(LogState.login)


@router.message(LogState.login, (F.text == "По email/login") | (F.text == "По телефону"))
async def but_text(message: Message, state: FSMContext):
    if message.text == "По email/login":
        await message.answer("Введите email или логин", reply_markup=kb_back_only)
        await state.set_state(LogState.email)
    elif message.text == "По телефону":
        await message.answer("Введите номер телефона", reply_markup=kb_back_only)
        await state.set_state(LogState.phone)


@router.message(LogState.email)
async def req_passw(message: Message, state: FSMContext):
    await state.update_data(email_mes=message.text)
    dt = await state.get_data()
    driver = await asyncio.to_thread(kin.open_film, dt["url_mes"])
    store_driver(message.from_user.id, driver)
    await state.update_data(driver=driver)
    await message.answer("Введите пароль", reply_markup=kb_back_only)
    await state.set_state(LogState.passw)


@router.message(LogState.passw)
async def log_email_passw(message: Message, state: FSMContext):
    await state.update_data(pssw_mail=message.text)
    dt = await state.get_data()
    await asyncio.to_thread(kin.log_in_mail, dt["driver"], dt["email_mes"], dt["pssw_mail"])
    await state.set_state(LogState.code)
    await message.answer("Введите код подтверждения", reply_markup=kb_back_only)


@router.message(LogState.code)
async def one_time_code(message: Message, state: FSMContext):
    await state.update_data(one_code_phone=message.text)
    dt = await state.get_data()
    await asyncio.to_thread(kin.login_code_mail, dt["driver"], dt["one_code_phone"])
    await state.clear()
    await message.answer("Просмотр фильма начался", reply_markup=kb_client_main)


@router.message(LogState.phone)
async def phone(message: Message, state: FSMContext):
    text = message.text or ""
    if looks_like_phone_code(text):
        return
    if not looks_like_phone(text):
        await message.answer(
            "Введите номер в виде `9274663071`. Если номер начинается с `+7`, `7` или `8`, я сам приведу его к нужному виду.",
            reply_markup=kb_back_only,
        )
        return

    normalized_phone = normalize_phone_for_login(text)
    await state.update_data(phone=normalized_phone)
    await message.answer(
        f"Проверьте номер: `{format_phone_for_display(normalized_phone)}`\n\nВсе верно?",
        reply_markup=kb_phone_confirm,
    )
    await state.set_state(LogState.phone_confirm)


@router.message(LogState.phone_confirm)
async def phone_confirm(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    if looks_like_phone_code(text):
        return
    if text == "Нет, ввести заново":
        await message.answer("Введите номер телефона еще раз", reply_markup=kb_back_only)
        await state.set_state(LogState.phone)
        return

    if not is_phone_confirmation_text(text):
        await message.answer("Подтвердите номер кнопкой ниже.", reply_markup=kb_phone_confirm)
        return

    dt = await state.get_data()
    await state.set_state(LogState.phone_wait)
    await message.answer("Открываю страницу и ввожу номер...", reply_markup=kb_back_only)
    driver = await asyncio.to_thread(kin.open_film, dt["url_mes"])
    store_driver(message.from_user.id, driver)
    await state.update_data(driver=driver)
    next_step = await asyncio.to_thread(kin.log_in_phone, driver, dt["phone"])

    if not await process_phone_next_step(message, state, driver, next_step):
        await message.answer("Не удалось определить следующий шаг после ввода номера", reply_markup=kb_back_only)


@router.message(LogState.phone_wait)
async def phone_wait(message: Message):
    return


@router.message(LogState.phone_captcha)
async def phone_captcha(message: Message, state: FSMContext):
    dt = await state.get_data()
    driver = dt.get("driver")
    if driver is None:
        await message.answer("Сессия браузера потеряна. Начните вход заново.", reply_markup=kb_client_main)
        return

    user_text = (message.text or "").strip()
    if user_text and user_text.lower() != "готово":
        await message.answer("Ввожу фразу в браузере и продолжаю...", reply_markup=kb_back_only)
        next_step = await asyncio.to_thread(kin.submit_image_captcha, driver, user_text)
    else:
        await message.answer("Проверяю, что открылось после капчи...", reply_markup=kb_back_only)
        next_step = await asyncio.to_thread(kin.continue_after_manual_step, driver)

    if not await process_phone_next_step(message, state, driver, next_step):
        await message.answer("Не удалось продолжить после капчи", reply_markup=kb_back_only)


@router.message(LogState.passw_phone)
async def phone_password(message: Message, state: FSMContext):
    if looks_like_phone_code(message.text or ""):
        await message.answer("Сейчас нужен пароль, а не код подтверждения.", reply_markup=kb_back_only)
        return

    await state.update_data(pssw_phone=message.text)
    dt = await state.get_data()
    driver = dt.get("driver")
    if driver is None:
        await message.answer("Сессия браузера потеряна. Начните вход заново.", reply_markup=kb_client_main)
        return

    next_step = await asyncio.to_thread(kin.submit_phone_password, driver, dt["pssw_phone"])
    if not await process_phone_next_step(message, state, driver, next_step):
        await message.answer("Не удалось завершить вход по паролю", reply_markup=kb_back_only)


@router.message(LogState.code_ph)
async def phone_code(message: Message, state: FSMContext):
    if not looks_like_phone_code(message.text or ""):
        return

    progress_message = await message.answer("Пробую завершить вход по коду...", reply_markup=kb_back_only)
    await state.update_data(one_code_phone=message.text)
    dt = await state.get_data()
    driver = dt.get("driver")
    if driver is None:
        await message.answer("Сессия браузера потеряна. Начните вход заново.", reply_markup=kb_client_main)
        return

    next_step = await asyncio.to_thread(kin.login_code_phone, driver, dt["one_code_phone"])
    if next_step is None:
        for _ in range(4):
            await asyncio.sleep(0.5)
            next_step = await asyncio.to_thread(kin.finish_after_login, driver)
            if next_step is not None:
                break
    if next_step in {"account_select", "profile_pin", "watch", "subscription_required"}:
        await safe_edit_or_answer(progress_message, message, "Код подтверждения принят.")
    if not await process_phone_next_step(message, state, driver, next_step):
        if await send_account_selection(message, state, driver):
            return
        await message.answer("Не удалось завершить вход по коду", reply_markup=kb_back_only)


@router.message(LogState.account_select)
async def account_select(message: Message, state: FSMContext):
    dt = await state.get_data()
    driver = dt.get("driver")
    accounts = dt.get("accounts", [])

    if driver is None:
        await message.answer("Сессия браузера потеряна. Начните вход заново.", reply_markup=kb_client_main)
        return

    selected = next((account for account in accounts if account["label"] == message.text), None)
    if selected is None:
        await message.answer(
            "Выберите аккаунт кнопкой из списка.",
            reply_markup=kb_accounts([a["label"] for a in accounts]),
        )
        return

    await message.answer("Продолжаю вход...", reply_markup=kb_back_only)
    next_step = await asyncio.to_thread(kin.continue_with_selected_account, driver, selected["index"])
    if next_step is None:
        next_step = await asyncio.to_thread(kin.recover_after_account_select, driver)
    if next_step is None:
        for _ in range(4):
            await asyncio.sleep(0.5)
            next_step = await asyncio.to_thread(kin.finish_after_login, driver)
            if next_step is not None:
                break

    if not await process_account_next_step(message, state, driver, next_step):
        await message.answer("Не удалось продолжить после выбора аккаунта", reply_markup=kb_back_only)


@router.message(LogState.profile_pin)
async def profile_pin(message: Message, state: FSMContext):
    if not looks_like_pin(message.text or ""):
        await message.answer("Введите PIN-код из 4 цифр.", reply_markup=kb_back_only)
        return

    await state.update_data(profile_pin=message.text)
    dt = await state.get_data()
    driver = dt.get("driver")
    if driver is None:
        await message.answer("Сессия браузера потеряна. Начните вход заново.", reply_markup=kb_client_main)
        return

    next_step = await asyncio.to_thread(kin.submit_profile_pin, driver, dt["profile_pin"])
    if next_step == "profile_pin":
        await message.answer("PIN-код не подошел. Введите PIN-код еще раз.", reply_markup=kb_back_only)
        await state.set_state(LogState.profile_pin)
    else:
        if not await process_phone_next_step(message, state, driver, next_step):
            await message.answer("Не удалось пройти PIN-код профиля", reply_markup=kb_back_only)
