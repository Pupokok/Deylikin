import asyncio
import logging
import re
import time
from urllib.parse import urlparse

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
ACTIVE_JOBS: dict[int, asyncio.Task] = {}
EMAIL_LOGIN_TAP_LIMIT = 3
EMAIL_LOGIN_COOLDOWN_SECONDS = 20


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


def looks_like_account_choice(text: str) -> bool:
    stripped = (text or "").strip()
    if not stripped:
        return False
    return stripped.startswith(("1.", "2.", "3.", "4.", "5.", "6.", "7.", "8.", "9."))


def normalize_kinopoisk_url(text: str) -> str | None:
    raw = (text or "").strip()
    if not raw:
        return None

    match = re.search(r"(https?://\S+|(?:www\.)?(?:hd\.)?kinopoisk\.ru/\S+)", raw, flags=re.IGNORECASE)
    if not match:
        return None

    url = match.group(1).strip(" \t\r\n<>.,)")
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return None
    if "kinopoisk.ru" not in (parsed.netloc or "").lower():
        return None
    return url


def extract_kinopoisk_url_from_message(message: Message) -> str | None:
    candidates: list[str] = []

    for raw_text in (getattr(message, "text", None), getattr(message, "caption", None)):
        if raw_text:
            candidates.append(raw_text)

    for entity_list_name, source_name in (("entities", "text"), ("caption_entities", "caption")):
        entity_list = getattr(message, entity_list_name, None) or []
        source_text = getattr(message, source_name, None) or ""
        for entity in entity_list:
            entity_url = getattr(entity, "url", None)
            if entity_url:
                candidates.append(entity_url)

            if getattr(entity, "type", None) == "url":
                offset = int(getattr(entity, "offset", 0))
                length = int(getattr(entity, "length", 0))
                fragment = source_text[offset : offset + length]
                if fragment:
                    candidates.append(fragment)

    link_preview_options = getattr(message, "link_preview_options", None)
    preview_url = getattr(link_preview_options, "url", None)
    if preview_url:
        candidates.append(preview_url)

    for candidate in candidates:
        normalized_url = normalize_kinopoisk_url(candidate)
        if normalized_url:
            return normalized_url
    return None


def store_driver(user_id: int, driver):
    ACTIVE_DRIVERS[user_id] = driver


async def close_driver_instance(driver):
    if driver is None:
        return
    try:
        await asyncio.to_thread(driver.quit)
    except Exception:
        pass
    try:
        service = getattr(driver, "service", None)
        if service is not None:
            await asyncio.to_thread(service.stop)
    except Exception:
        pass


async def release_driver(user_id: int):
    driver = ACTIVE_DRIVERS.pop(user_id, None)
    await close_driver_instance(driver)


async def cancel_user_job(user_id: int):
    task = ACTIVE_JOBS.pop(user_id, None)
    if task is not None and not task.done():
        task.cancel()


async def release_driver_from_state(state: FSMContext):
    data = await state.get_data()
    driver = data.get("driver")
    await close_driver_instance(driver)
    if "driver" in data:
        await state.update_data(driver=None)


async def safe_edit_or_answer(progress_message: Message, fallback_message: Message, text: str):
    try:
        await progress_message.edit_text(text)
    except TelegramBadRequest:
        await fallback_message.answer(text, reply_markup=kb_back_only)


def start_background_job(user_id: int, coroutine) -> asyncio.Task:
    task = asyncio.create_task(coroutine)
    ACTIVE_JOBS[user_id] = task

    def _cleanup(done_task: asyncio.Task):
        if ACTIVE_JOBS.get(user_id) is done_task:
            ACTIVE_JOBS.pop(user_id, None)

    task.add_done_callback(_cleanup)
    return task


async def start_background_action(message: Message, state: FSMContext, text: str, coroutine):
    await state.set_state(LogState.busy)
    await message.answer(text, reply_markup=kb_back_only)
    start_background_job(message.from_user.id, coroutine)


async def ensure_driver(message: Message, driver) -> bool:
    if driver is not None:
        return True
    await message.answer("Сессия браузера потеряна. Начните вход заново.", reply_markup=kb_client_main)
    return False


async def resolve_next_step(driver, retries: int = 4, delay: float = 0.5) -> str | None:
    next_step = await asyncio.to_thread(kin.finish_after_login, driver)
    if next_step is not None:
        return next_step

    for _ in range(retries):
        await asyncio.sleep(delay)
        next_step = await asyncio.to_thread(kin.finish_after_login, driver)
        if next_step is not None:
            return next_step
    return None


async def state_is(state: FSMContext, expected_state: str) -> bool:
    return await state.get_state() == expected_state


def background_mode_enabled(data: dict) -> bool:
    return bool(data.get("background_mode"))


def login_step_blocked(data: dict) -> bool:
    return time.time() < float(data.get("login_blocked_until", 0))


def login_block_remaining(data: dict) -> int:
    remaining = int(float(data.get("login_blocked_until", 0)) - time.time())
    return max(remaining, 0)


def account_labels(accounts: list[dict]) -> list[str]:
    return [account["label"] for account in accounts]


async def answer_with_accounts(message: Message, text: str, accounts: list[dict]):
    await message.answer(text, reply_markup=kb_accounts(account_labels(accounts)))


async def send_account_selection(message: Message, state: FSMContext, driver) -> bool:
    accounts = await asyncio.to_thread(kin.extract_accounts, driver)
    if not accounts:
        await message.answer("Не удалось получить список аккаунтов")
        return False

    await state.update_data(accounts=accounts)
    await answer_with_accounts(
        message,
        "Сейчас выбираем именно Яндекс-аккаунт, не профиль Кинопоиска.\n\nВыберите аккаунт",
        accounts,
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
            "Браузер был закрыт. Сначала настройте PIN, потом запустите вход еще раз.",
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
        is_amediateka_required = kin.is_amediateka_required_page(driver)
        await release_driver(message.from_user.id)
        await state.clear()
        if is_amediateka_required:
            await message.answer(
                "Вход выполнен, но для этого сериала нужна подписка Амедиатеки. "
                "Браузер был закрыт, чтобы не держать лишнюю память.",
                reply_markup=kb_client_main,
            )
        else:
            await message.answer(
                "Вход выполнен, но на этом аккаунте нет активной подписки для просмотра. "
                "Браузер был закрыт, чтобы не держать лишнюю память.",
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


async def run_phone_login_background(message: Message, state: FSMContext, url: str, phone: str):
    driver = None
    try:
        driver = await asyncio.to_thread(kin.open_film, url, True)
        if not await state_is(state, LogState.busy.state):
            await close_driver_instance(driver)
            return

        store_driver(message.from_user.id, driver)
        await state.update_data(driver=driver)
        next_step = await asyncio.to_thread(kin.log_in_phone, driver, phone)

        if not await state_is(state, LogState.busy.state):
            await release_driver(message.from_user.id)
            await release_driver_from_state(state)
            return

        if not await process_phone_next_step(message, state, driver, next_step):
            await message.answer("Не удалось определить следующий шаг после ввода номера", reply_markup=kb_back_only)
    except asyncio.CancelledError:
        if driver is not None:
            await close_driver_instance(driver)
        raise
    except Exception:
        logging.exception("Background phone login failed")
        await release_driver(message.from_user.id)
        await release_driver_from_state(state)
        await state.clear()
        if not normalize_kinopoisk_url(url):
            await message.answer("Ссылка на Кинопоиск распознана неверно. Отправьте полную ссылку еще раз.", reply_markup=kb_client_main)
        else:
            await message.answer("Не удалось продолжить вход. Попробуйте еще раз.", reply_markup=kb_client_main)


async def run_captcha_background(message: Message, state: FSMContext, driver, user_text: str):
    try:
        if user_text and user_text.lower() != "готово":
            next_step = await asyncio.to_thread(kin.submit_image_captcha, driver, user_text)
        else:
            next_step = await asyncio.to_thread(kin.continue_after_manual_step, driver)

        if not await state_is(state, LogState.busy.state):
            return

        if not await process_phone_next_step(message, state, driver, next_step):
            await message.answer("Не удалось продолжить после капчи", reply_markup=kb_back_only)
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.exception("Background captcha handling failed")
        await message.answer("Не удалось продолжить после капчи", reply_markup=kb_back_only)


async def run_phone_password_background(message: Message, state: FSMContext, driver, password: str):
    try:
        next_step = await asyncio.to_thread(kin.submit_phone_password, driver, password)
        if not await state_is(state, LogState.busy.state):
            return

        if not await process_phone_next_step(message, state, driver, next_step):
            await message.answer("Не удалось завершить вход по паролю", reply_markup=kb_back_only)
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.exception("Background phone password failed")
        await message.answer("Не удалось завершить вход по паролю", reply_markup=kb_back_only)


async def run_phone_code_background(
    message: Message,
    state: FSMContext,
    driver,
    code: str,
    progress_message: Message,
):
    try:
        next_step = await asyncio.to_thread(kin.login_code_phone, driver, code)
        if next_step is None:
            next_step = await resolve_next_step(driver)

        if not await state_is(state, LogState.busy.state):
            return

        if next_step in {"account_select", "profile_pin", "watch", "subscription_required"}:
            await safe_edit_or_answer(progress_message, message, "Код подтверждения принят.")

        if not await process_phone_next_step(message, state, driver, next_step):
            if await send_account_selection(message, state, driver):
                return
            await message.answer("Не удалось завершить вход по коду", reply_markup=kb_back_only)
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.exception("Background phone code failed")
        await message.answer("Не удалось завершить вход по коду", reply_markup=kb_back_only)


async def run_account_select_background(message: Message, state: FSMContext, driver, selected_index: int):
    try:
        next_step = await asyncio.to_thread(kin.continue_with_selected_account, driver, selected_index)
        if next_step is None:
            next_step = await asyncio.to_thread(kin.recover_after_account_select, driver)
        if next_step is None:
            next_step = await resolve_next_step(driver)

        if not await state_is(state, LogState.busy.state):
            return

        if not await process_account_next_step(message, state, driver, next_step):
            await message.answer("Не удалось продолжить после выбора аккаунта", reply_markup=kb_back_only)
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.exception("Background account select failed")
        await message.answer("Не удалось продолжить после выбора аккаунта", reply_markup=kb_back_only)


async def run_profile_pin_background(message: Message, state: FSMContext, driver, pin_code: str):
    try:
        next_step = await asyncio.to_thread(kin.submit_profile_pin, driver, pin_code)
        if not await state_is(state, LogState.busy.state):
            return

        if next_step == "profile_pin":
            await message.answer("PIN-код не подошел. Введите PIN-код еще раз.", reply_markup=kb_back_only)
            await state.set_state(LogState.profile_pin)
            return

        if next_step is None:
            next_step = await resolve_next_step(driver)

        if not await process_phone_next_step(message, state, driver, next_step):
            await message.answer("Не удалось пройти PIN-код профиля", reply_markup=kb_back_only)
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.exception("Background profile pin failed")
        await message.answer("Не удалось пройти PIN-код профиля", reply_markup=kb_back_only)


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
    await cancel_user_job(message.from_user.id)
    await release_driver(message.from_user.id)
    await release_driver_from_state(state)
    await state.clear()
    await message.answer("Вы в главном меню", reply_markup=kb_client_main)


@router.message(F.text == "Начать просмотр")
async def start_view(message: Message, state: FSMContext):
    await cancel_user_job(message.from_user.id)
    await state.update_data(background_mode=False)
    await state.set_state(LogState.view)
    await message.answer("Отправьте ссылку на фильм или серию сериала")


@router.message(F.text == "Фоновый запуск")
async def start_view_background(message: Message, state: FSMContext):
    await cancel_user_job(message.from_user.id)
    await state.update_data(background_mode=True)
    await state.set_state(LogState.view)
    await message.answer("Отправьте ссылку на фильм или серию сериала")


@router.message(LogState.view)
async def view(message: Message, state: FSMContext):
    await cancel_user_job(message.from_user.id)
    await release_driver(message.from_user.id)
    normalized_url = extract_kinopoisk_url_from_message(message)
    if not normalized_url:
        await message.answer(
            "Не вижу корректную ссылку Кинопоиска. Можно отправить как обычную ссылку, так и карточку-превью.",
            reply_markup=kb_back_only,
        )
        return
    await message.answer(
        "Ссылка получена. Выберите, как войти:",
        reply_markup=kb_log_in,
    )
    await state.update_data(url_mes=normalized_url)
    await state.set_state(LogState.login)


@router.message(LogState.login)
async def but_text(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    data = await state.get_data()

    if login_step_blocked(data):
        await message.answer(
            f"Хватит тыкать. Подождите {login_block_remaining(data)} сек. перед следующей попыткой.",
            reply_markup=kb_log_in,
        )
        return

    if data.get("login_blocked_until") and not login_step_blocked(data):
        await state.update_data(email_login_taps=0, login_blocked_until=0)
        data = await state.get_data()

    if text == "По email/login":
        email_taps = int(data.get("email_login_taps", 0)) + 1
        updates = {"email_login_taps": email_taps}

        if email_taps > EMAIL_LOGIN_TAP_LIMIT:
            updates["login_blocked_until"] = time.time() + EMAIL_LOGIN_COOLDOWN_SECONDS
            await state.update_data(**updates)
            await message.answer(
                f"Вход по email/login пока в разработке. Хватит тыкать, подождите {EMAIL_LOGIN_COOLDOWN_SECONDS} сек.",
                reply_markup=kb_log_in,
            )
            return

        await state.update_data(**updates)
        await message.answer("Вход по email/login пока в разработке.", reply_markup=kb_log_in)
        return

    if text == "По телефону":
        await state.update_data(email_login_taps=0, login_blocked_until=0)
        await message.answer("Введите номер телефона", reply_markup=kb_back_only)
        await state.set_state(LogState.phone)
        return

    await message.answer(
        "Выберите способ входа: `По телефону` или `По email/login`.",
        reply_markup=kb_log_in,
    )


@router.message(LogState.email)
async def req_passw(message: Message, state: FSMContext):
    await state.update_data(email_mes=message.text)
    dt = await state.get_data()
    driver = await asyncio.to_thread(kin.open_film, dt["url_mes"])
    if not await state_is(state, LogState.email.state):
        await close_driver_instance(driver)
        return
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
        await message.answer("Сейчас нужен номер телефона, а код из 6 цифр пока отправлять не нужно.", reply_markup=kb_back_only)
        return
    if looks_like_pin(text):
        await message.answer("Сейчас нужен номер телефона, а не PIN-код.", reply_markup=kb_back_only)
        return
    if looks_like_account_choice(text):
        await message.answer("Сейчас еще рано выбирать аккаунт. Сначала введите номер телефона.", reply_markup=kb_back_only)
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
        await message.answer("Сначала подтвердите номер кнопкой ниже. Код понадобится на следующем шаге.", reply_markup=kb_phone_confirm)
        return
    if looks_like_pin(text):
        await message.answer("Сейчас нужен ответ по номеру телефона, а не PIN-код.", reply_markup=kb_phone_confirm)
        return
    if looks_like_account_choice(text):
        await message.answer("Сейчас еще не шаг выбора аккаунта. Сначала подтвердите номер.", reply_markup=kb_phone_confirm)
        return
    if looks_like_phone(text):
        normalized_phone = normalize_phone_for_login(text)
        await state.update_data(phone=normalized_phone)
        await message.answer(
            f"Понял новый номер. Проверьте: `{format_phone_for_display(normalized_phone)}`\n\nВсе верно?",
            reply_markup=kb_phone_confirm,
        )
        return
    if text == "Нет, ввести заново":
        await message.answer("Введите номер телефона еще раз", reply_markup=kb_back_only)
        await state.set_state(LogState.phone)
        return

    if not is_phone_confirmation_text(text):
        await message.answer("Подтвердите номер кнопкой ниже.", reply_markup=kb_phone_confirm)
        return

    dt = await state.get_data()
    if background_mode_enabled(dt):
        await start_background_action(
            message,
            state,
            "Открываю страницу и ввожу номер...",
            run_phone_login_background(message, state, dt["url_mes"], dt["phone"]),
        )
        return

    await state.set_state(LogState.phone_wait)
    await message.answer("Открываю страницу и ввожу номер...", reply_markup=kb_back_only)
    driver = await asyncio.to_thread(kin.open_film, dt["url_mes"])
    if not await state_is(state, LogState.phone_wait.state):
        await close_driver_instance(driver)
        return
    store_driver(message.from_user.id, driver)
    await state.update_data(driver=driver)
    next_step = await asyncio.to_thread(kin.log_in_phone, driver, dt["phone"])
    if not await state_is(state, LogState.phone_wait.state):
        await release_driver(message.from_user.id)
        await release_driver_from_state(state)
        return

    if not await process_phone_next_step(message, state, driver, next_step):
        await message.answer("Не удалось определить следующий шаг после ввода номера", reply_markup=kb_back_only)


@router.message(LogState.phone_wait)
async def phone_wait(message: Message):
    return


@router.message(LogState.busy)
async def busy(message: Message):
    await message.answer(
        "Сейчас идет фоновая обработка. Подождите немного или нажмите `Вернуться в главное меню`.",
        reply_markup=kb_back_only,
    )


@router.message(LogState.phone_captcha)
async def phone_captcha(message: Message, state: FSMContext):
    dt = await state.get_data()
    driver = dt.get("driver")
    if not await ensure_driver(message, driver):
        return

    user_text = (message.text or "").strip()
    if looks_like_phone_code(user_text):
        await message.answer("Сейчас нужен текст с картинки или слово `готово`, если вы уже ввели фразу в браузере вручную.", reply_markup=kb_back_only)
        return
    if looks_like_pin(user_text):
        await message.answer("Сейчас нужен текст с картинки, а не PIN-код.", reply_markup=kb_back_only)
        return
    if looks_like_account_choice(user_text):
        await message.answer("Сейчас еще не шаг выбора аккаунта. Сначала нужно пройти капчу.", reply_markup=kb_back_only)
        return
    dt = await state.get_data()
    background_mode = background_mode_enabled(dt)
    if user_text and user_text.lower() != "готово":
        if background_mode:
            await start_background_action(
                message,
                state,
                "Ввожу фразу в браузере и продолжаю...",
                run_captcha_background(message, state, driver, user_text),
            )
            return

        await message.answer("Ввожу фразу в браузере и продолжаю...", reply_markup=kb_back_only)
        next_step = await asyncio.to_thread(kin.submit_image_captcha, driver, user_text)
    else:
        if background_mode:
            await start_background_action(
                message,
                state,
                "Проверяю, что открылось после капчи...",
                run_captcha_background(message, state, driver, user_text),
            )
            return

        await message.answer("Проверяю, что открылось после капчи...", reply_markup=kb_back_only)
        next_step = await asyncio.to_thread(kin.continue_after_manual_step, driver)

    if not await process_phone_next_step(message, state, driver, next_step):
        await message.answer("Не удалось продолжить после капчи", reply_markup=kb_back_only)


@router.message(LogState.passw_phone)
async def phone_password(message: Message, state: FSMContext):
    if looks_like_phone_code(message.text or ""):
        await message.answer("Сейчас нужен пароль, а не код подтверждения.", reply_markup=kb_back_only)
        return
    if looks_like_pin(message.text or ""):
        await message.answer("Сейчас нужен пароль, а не PIN-код профиля.", reply_markup=kb_back_only)
        return
    if looks_like_account_choice(message.text or ""):
        await message.answer("Сейчас еще не шаг выбора аккаунта. Сначала нужен пароль.", reply_markup=kb_back_only)
        return

    await state.update_data(pssw_phone=message.text)
    dt = await state.get_data()
    driver = dt.get("driver")
    if not await ensure_driver(message, driver):
        return

    if background_mode_enabled(dt):
        await start_background_action(
            message,
            state,
            "Проверяю пароль и продолжаю вход...",
            run_phone_password_background(message, state, driver, dt["pssw_phone"]),
        )
        return

    next_step = await asyncio.to_thread(kin.submit_phone_password, driver, dt["pssw_phone"])
    if not await process_phone_next_step(message, state, driver, next_step):
        await message.answer("Не удалось завершить вход по паролю", reply_markup=kb_back_only)


@router.message(LogState.code_ph)
async def phone_code(message: Message, state: FSMContext):
    incoming_text = message.text or ""
    if looks_like_pin(incoming_text):
        await message.answer("Сейчас нужен код подтверждения из 6 цифр, а не PIN-код из 4 цифр.", reply_markup=kb_back_only)
        return
    if looks_like_phone(incoming_text):
        await message.answer("Сейчас уже жду код подтверждения из 6 цифр, а не номер телефона.", reply_markup=kb_back_only)
        return
    if looks_like_account_choice(incoming_text):
        await message.answer("Сначала завершите шаг с кодом подтверждения, потом уже будем выбирать аккаунт.", reply_markup=kb_back_only)
        return
    if is_phone_confirmation_text(incoming_text) or incoming_text == "Нет, ввести заново":
        await message.answer("Сейчас уже идет шаг кода подтверждения. Отправьте код из 6 цифр.", reply_markup=kb_back_only)
        return
    if not looks_like_phone_code(incoming_text):
        await message.answer("Введите код подтверждения из 6 цифр.", reply_markup=kb_back_only)
        return

    progress_message = await message.answer("Пробую завершить вход по коду...", reply_markup=kb_back_only)
    await state.update_data(one_code_phone=incoming_text)
    dt = await state.get_data()
    driver = dt.get("driver")
    if not await ensure_driver(message, driver):
        return

    if background_mode_enabled(dt):
        await state.set_state(LogState.busy)
        start_background_job(
            message.from_user.id,
            run_phone_code_background(message, state, driver, dt["one_code_phone"], progress_message),
        )
        return

    next_step = await asyncio.to_thread(kin.login_code_phone, driver, dt["one_code_phone"])
    if next_step is None:
        next_step = await resolve_next_step(driver)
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

    if not await ensure_driver(message, driver):
        return

    selected = next((account for account in accounts if account["label"] == message.text), None)
    if selected is None:
        if looks_like_phone_code(message.text or ""):
            await answer_with_accounts(
                message,
                "Сейчас нужно выбрать Яндекс-аккаунт кнопкой из списка, а не отправлять код.",
                accounts,
            )
            return
        if looks_like_pin(message.text or ""):
            await answer_with_accounts(
                message,
                "Сейчас нужно выбрать Яндекс-аккаунт кнопкой из списка, а не вводить PIN-код.",
                accounts,
            )
            return
        await answer_with_accounts(
            message,
            "Выберите аккаунт кнопкой из списка.",
            accounts,
        )
        return

    if background_mode_enabled(dt):
        await start_background_action(
            message,
            state,
            "Продолжаю вход...",
            run_account_select_background(message, state, driver, selected["index"]),
        )
        return

    await message.answer("Продолжаю вход...", reply_markup=kb_back_only)
    next_step = await asyncio.to_thread(kin.continue_with_selected_account, driver, selected["index"])
    if next_step is None:
        next_step = await asyncio.to_thread(kin.recover_after_account_select, driver)
    if next_step is None:
        next_step = await resolve_next_step(driver)

    if not await process_account_next_step(message, state, driver, next_step):
        await message.answer("Не удалось продолжить после выбора аккаунта", reply_markup=kb_back_only)


@router.message(LogState.profile_pin)
async def profile_pin(message: Message, state: FSMContext):
    incoming_text = message.text or ""
    if looks_like_phone_code(incoming_text):
        await message.answer("Сейчас нужен PIN-код профиля из 4 цифр, а не код подтверждения из 6 цифр.", reply_markup=kb_back_only)
        return
    if looks_like_phone(incoming_text):
        await message.answer("Сейчас нужен PIN-код профиля из 4 цифр, а не номер телефона.", reply_markup=kb_back_only)
        return
    if looks_like_account_choice(incoming_text):
        await message.answer("Шаг выбора аккаунта уже пройден. Сейчас нужен PIN-код профиля из 4 цифр.", reply_markup=kb_back_only)
        return
    if not looks_like_pin(incoming_text):
        await message.answer("Введите PIN-код из 4 цифр.", reply_markup=kb_back_only)
        return

    await state.update_data(profile_pin=incoming_text)
    dt = await state.get_data()
    driver = dt.get("driver")
    if not await ensure_driver(message, driver):
        return

    if background_mode_enabled(dt):
        await start_background_action(
            message,
            state,
            "Проверяю PIN-код профиля...",
            run_profile_pin_background(message, state, driver, dt["profile_pin"]),
        )
        return

    next_step = await asyncio.to_thread(kin.submit_profile_pin, driver, dt["profile_pin"])
    if next_step == "profile_pin":
        await message.answer("PIN-код не подошел. Введите PIN-код еще раз.", reply_markup=kb_back_only)
        await state.set_state(LogState.profile_pin)
    else:
        if next_step is None:
            next_step = await resolve_next_step(driver)
        if not await process_phone_next_step(message, state, driver, next_step):
            await message.answer("Не удалось пройти PIN-код профиля", reply_markup=kb_back_only)
