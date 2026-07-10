import logging
import tempfile

from pathlib import Path
from time import sleep, time

from selenium import webdriver
from selenium.common.exceptions import (
    ElementNotInteractableException,
    NoSuchElementException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


logging.basicConfig(level=logging.INFO)

DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)


def uas():
    headers = {"user-agent": DESKTOP_USER_AGENT}
    print(headers)
    return headers


def element_exists(driver, by, value):
    try:
        return bool(driver.find_elements(by, value))
    except WebDriverException:
        return False


def visible_element_exists(driver, by, value):
    try:
        return any(element.is_displayed() for element in driver.find_elements(by, value))
    except WebDriverException:
        return False


def visible_elements_count(driver, by, value):
    try:
        return sum(1 for element in driver.find_elements(by, value) if element.is_displayed())
    except WebDriverException:
        return 0


def get_body_text(driver):
    try:
        return driver.find_element(By.TAG_NAME, "body").text
    except Exception:
        return ""


def body_contains_any(driver, phrases):
    body_text = get_body_text(driver).lower()
    return any(phrase.lower() in body_text for phrase in phrases)


def text_contains_any(text, phrases):
    lowered = (text or "").lower()
    return any(phrase.lower() in lowered for phrase in phrases)


def get_current_url(driver):
    try:
        return driver.current_url
    except WebDriverException:
        return ""


def has_visible_text_button(driver, texts):
    for text in texts:
        if visible_element_exists(driver, By.XPATH, f"//button[contains(., '{text}')]"):
            return True
        if visible_element_exists(driver, By.XPATH, f"//a[contains(., '{text}')]"):
            return True
    return False


def is_account_selection_screen(driver, current_url, body_text):
    if "passport.yandex.ru" not in current_url:
        return False
    if "auth/suggest" in current_url:
        return True
    if text_contains_any(body_text, ["Р’С‹Р±РµСЂРёС‚Рµ Р°РєРєР°СѓРЅС‚", "РќР°С€Р»Рё РЅРµСЃРєРѕР»СЊРєРѕ СЃ СЌС‚РёРјРё РґР°РЅРЅС‹РјРё"]):
        if has_visible_text_button(driver, ["РќРµС‚ РЅСѓР¶РЅРѕРіРѕ Р°РєРєР°СѓРЅС‚Р°"]):
            return True
        if extract_accounts(driver):
            return True
    return False


def is_profile_selection_screen(current_url, body_text):
    if "/profiles" in current_url and "passport.yandex.ru" not in current_url:
        return True
    return text_contains_any(body_text, ["РђРґРјРёРЅРёСЃС‚СЂР°С‚РѕСЂ", "РџСЂРёРіР»Р°СЃРёС‚СЊ РІ СЃРµРјСЊСЋ"])


def is_profile_pin_setup_screen(driver, current_url, body_text):
    return (
        "passport.yandex.ru" not in current_url
        and text_contains_any(body_text, ["РЈСЃС‚Р°РЅРѕРІРёС‚Рµ РџРРќ-РєРѕРґ", "РЈСЃС‚Р°РЅРѕРІРёС‚Рµ PIN-РєРѕРґ"])
        and has_visible_text_button(driver, ["РЈСЃС‚Р°РЅРѕРІРёС‚СЊ", "РќРµ РЅСѓР¶РЅРѕ"])
    )


def is_profile_pin_screen(current_url, body_text, driver):
    return (
        "adultPinCodeModal" in current_url
        or text_contains_any(body_text, ["Р’РІРµРґРёС‚Рµ РџРРќ-РєРѕРґ", "Р’РІРµРґРёС‚Рµ РїРёРЅ-РєРѕРґ"])
        or visible_elements_count(driver, By.CSS_SELECTOR, "input[aria-label='Р’РІРµРґРёС‚Рµ РїРёРЅ-РєРѕРґ']") == 4
        or visible_elements_count(driver, By.CSS_SELECTOR, "input[inputmode='numeric'][maxlength='1']") == 4
    )


def is_watch_screen(driver, current_url, body_text):
    if "/player/" in current_url or "fullscreen" in current_url:
        return True
    if "hd.kinopoisk.ru/film/" not in current_url:
        return False
    if is_subscription_required_page(driver):
        return False
    if element_exists(driver, By.CSS_SELECTOR, "[data-tid='OfferButton']"):
        return True
    if element_exists(driver, By.CLASS_NAME, "watch-online-button"):
        return True
    if has_visible_text_button(driver, ["РЎРјРѕС‚СЂРµС‚СЊ С„РёР»СЊРј", "РџСЂРѕРґРѕР»Р¶РёС‚СЊ РїСЂРѕСЃРјРѕС‚СЂ", "РЎРјРѕС‚СЂРµС‚СЊ"]):
        return True
    return text_contains_any(body_text, ["РџСЂРѕРґРѕР»Р¶РёС‚СЊ РїСЂРѕСЃРјРѕС‚СЂ", "РЎРјРѕС‚СЂРµС‚СЊ С„РёР»СЊРј"])


def is_subscription_required_page(driver):
    phrases = [
        "Подключить и смотреть",
        "Мультиподписка Яндекс Плюс",
        "Первый месяц за 1",
        "Подключится сразу, продлевается автоматически",
    ]
    return body_contains_any(driver, phrases)


def is_amediateka_required_page(driver):
    phrases = [
        "Сериал Амедиатеки",
        "Мультиподписка Плюс с Амедиатекой",
        "Плюс с Амедиатекой",
        "Амедиатеки",
    ]
    return body_contains_any(driver, phrases)


def wait_document_ready(driver, timeout=15):
    WebDriverWait(driver, timeout).until(
        lambda d: d.execute_script("return document.readyState") in {"interactive", "complete"}
    )


def click_any_text_button(driver, texts, timeout=4):
    for text in texts:
        try:
            button = WebDriverWait(driver, timeout).until(
                EC.element_to_be_clickable((By.XPATH, f"//button[contains(., '{text}')]"))
            )
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
            button.click()
            logging.info("Clicked button with text: %s", text)
            return True
        except Exception:
            continue
    return False


def click_watch_button(driver):
    selectors = [
        (By.CLASS_NAME, "watch-online-button"),
        (By.CSS_SELECTOR, "[data-tid='OfferButton']"),
        (By.XPATH, "//button[contains(., 'Смотреть фильм')]"),
        (By.XPATH, "//a[contains(., 'Смотреть фильм')]"),
        (By.XPATH, "//button[contains(., 'Смотреть сериал')]"),
        (By.XPATH, "//a[contains(., 'Смотреть сериал')]"),
        (By.XPATH, "//button[contains(., 'Продолжить просмотр')]"),
        (By.XPATH, "//a[contains(., 'Продолжить просмотр')]"),
    ]

    for by, value in selectors:
        try:
            button = WebDriverWait(driver, 6).until(EC.element_to_be_clickable((by, value)))
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
            sleep(0.3)
            button.click()
            logging.info("Watch button clicked.")
            return True
        except Exception:
            try:
                button = driver.find_element(by, value)
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
                driver.execute_script("arguments[0].click();", button)
                logging.info("Watch button clicked by JS fallback.")
                return True
            except Exception:
                continue

    if click_any_text_button(driver, ["Смотреть фильм", "Смотреть сериал", "Продолжить просмотр", "Смотреть"], timeout=2):
        logging.info("Watch button clicked by text fallback.")
        return True

    logging.error("Watch button was not found.")
    return False


def click_phone_submit(driver):
    selectors = [
        (By.XPATH, "//button[@type='submit']"),
        (By.XPATH, "//button[contains(., 'Продолжить')]"),
        (By.XPATH, "//button[contains(., 'Далее')]"),
        (By.XPATH, "//button[contains(., 'Войти')]"),
    ]

    for by, value in selectors:
        try:
            button = WebDriverWait(driver, 2).until(EC.element_to_be_clickable((by, value)))
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
            button.click()
            logging.info("Phone login: submit button clicked.")
            return True
        except Exception:
            continue

    logging.info("Phone login: submit button not found.")
    return False


def captcha(driver):
    try:
        text_element = driver.find_element(By.CLASS_NAME, "CheckboxCaptcha")
        if text_element:
            button = WebDriverWait(driver, 7).until(
                EC.element_to_be_clickable((By.ID, "js-button"))
            )
            button.click()
        return True
    except NoSuchElementException:
        return True
    except (TimeoutException, ElementNotInteractableException, WebDriverException) as e:
        logging.error("Captcha handling error: %s", e)
        return False


def window_promo(driver):
    promo_selectors = [
        (By.CSS_SELECTOR, "button[aria-label='Закрыть']"),
        (By.CSS_SELECTOR, "[data-tid='close-button']"),
        (By.XPATH, "//button[contains(@class, 'close')]"),
        (By.XPATH, "//*[@role='dialog']//button[contains(@aria-label, 'Закрыть')]"),
        (By.XPATH, "//*[@role='dialog']//*[name()='svg']/ancestor::button[1]"),
        (By.XPATH, "//*[contains(@class, 'styles_root')]//*[name()='svg']/ancestor::button[1]"),
        (By.XPATH, "//div[contains(@class, 'styles_root')]//*[contains(@class, 'styles_close')]"),
    ]

    for by, value in promo_selectors:
        try:
            cross = WebDriverWait(driver, 2).until(EC.element_to_be_clickable((by, value)))
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", cross)
            cross.click()
            logging.info("Promo window closed.")
            return True
        except (TimeoutException, ElementNotInteractableException, WebDriverException):
            continue

    try:
        dialogs = driver.find_elements(By.XPATH, "//*[@role='dialog']")
        for dialog in dialogs:
            if not dialog.is_displayed():
                continue
            close_buttons = dialog.find_elements(By.XPATH, ".//button")
            for button in close_buttons:
                try:
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
                    driver.execute_script("arguments[0].click();", button)
                    logging.info("Promo window closed by dialog fallback.")
                    return True
                except Exception:
                    continue
    except WebDriverException:
        pass

    logging.info("Promo window not shown.")
    return True


def find_phone_input(driver, timeout=8):
    selectors = [
        (By.ID, "passp-field-phone"),
        (By.CSS_SELECTOR, "input[name='phone']"),
        (By.CSS_SELECTOR, "input[type='tel']"),
        (By.XPATH, "//input[contains(@id, 'phone') and not(contains(@id, 'Code'))]"),
        (By.XPATH, "//input[@type='tel' and (not(@maxlength) or @maxlength!='1')]"),
        (By.XPATH, "//input[@inputmode='tel' and (not(@maxlength) or @maxlength!='1')]"),
    ]

    deadline = time() + timeout
    while time() < deadline:
        for by, value in selectors:
            try:
                for element in driver.find_elements(by, value):
                    if element.is_displayed():
                        return element, f"{by}={value}"
            except WebDriverException:
                continue
        sleep(0.25)

    raise TimeoutException("Phone input not found")


def find_code_inputs(driver, timeout=8):
    selectors = [
        (By.ID, "passp-field-phoneCode"),
        (By.XPATH, "//input[contains(@id, 'phoneCode')]"),
        (By.XPATH, "//input[@type='tel' or @inputmode='numeric' or @inputmode='tel']"),
    ]

    deadline = time() + timeout
    while time() < deadline:
        for by, value in selectors:
            try:
                elements = [element for element in driver.find_elements(by, value) if element.is_displayed()]
                if elements:
                    return elements
            except WebDriverException:
                continue
        sleep(0.25)

    raise TimeoutException("Code input not found")


def wait_for_post_phone_transition(driver, timeout=8):
    start_url = driver.current_url
    end_time = time() + timeout
    while time() < end_time:
        try:
            current_url = driver.current_url
            phone_present = (
                element_exists(driver, By.ID, "passp-field-phone")
                or element_exists(driver, By.CSS_SELECTOR, "input[name='phone']")
                or element_exists(driver, By.CSS_SELECTOR, "input[type='tel']")
            )
            code_present = element_exists(driver, By.ID, "passp-field-phoneCode")
            password_present = element_exists(driver, By.ID, "passp-field-passwd")
            if current_url != start_url or code_present or password_present or not phone_present:
                return True
        except WebDriverException:
            return False
        sleep(0.25)
    return False


def wait_for_post_code_transition(driver, timeout=12):
    start_url = driver.current_url
    start_body = get_body_text(driver)[:200]
    end_time = time() + timeout
    while time() < end_time:
        try:
            current_url = driver.current_url
            body_text = get_body_text(driver)
            visible_code_inputs = visible_elements_count(
                driver,
                By.XPATH,
                "//input[@type='tel' or @inputmode='numeric' or @inputmode='tel']",
            )
            if "auth/code" not in current_url:
                return True
            if "Выберите аккаунт" in body_text or "Нашли несколько с этими данными" in body_text:
                return True
            if "Введите код из пуш" not in body_text and body_text[:200] != start_body:
                return True
            if visible_code_inputs == 0:
                return True
        except WebDriverException:
            return False
        sleep(0.25)
    return False


def save_browser_screenshot(driver, prefix="kinopoisk"):
    screenshot_path = Path(tempfile.gettempdir()) / f"{prefix}_{int(time())}.png"
    driver.save_screenshot(str(screenshot_path))
    logging.info("Screenshot saved: %s", screenshot_path)
    return str(screenshot_path)


def submit_image_captcha(driver, captcha_text):
    selectors = [
        (By.CSS_SELECTOR, "input[type='text']"),
        (By.XPATH, "//input[contains(@placeholder, 'символ')]"),
        (By.XPATH, "//input[contains(@aria-label, 'символ')]"),
    ]

    field = None
    for by, value in selectors:
        try:
            candidates = [element for element in driver.find_elements(by, value) if element.is_displayed()]
            if candidates:
                field = candidates[0]
                break
        except WebDriverException:
            continue

    if field is None:
        logging.error("Captcha input not found.")
        return None

    try:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", field)
        field.click()
        try:
            field.clear()
        except Exception:
            pass

        try:
            field.send_keys(Keys.CONTROL, "a")
            field.send_keys(Keys.BACKSPACE)
        except Exception:
            pass

        driver.execute_script(
            """
            const input = arguments[0];
            const value = arguments[1];
            input.focus();
            input.value = '';
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.value = value;
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
            """,
            field,
            captcha_text,
        )

        current_value = field.get_attribute("value") or ""
        logging.info("Captcha value after JS set = %s", current_value)

        if current_value.strip() != captcha_text.strip():
            field.click()
            field.send_keys(captcha_text)
            current_value = field.get_attribute("value") or ""
            logging.info("Captcha value after send_keys = %s", current_value)

        submit_clicked = click_any_text_button(driver, ["Отправить"], timeout=2)
        if not submit_clicked:
            field.send_keys(Keys.ENTER)
    except Exception as e:
        logging.error("Captcha submit error: %s", e)
        return None

    sleep(1)
    logging.info("Captcha body after submit = %s", get_body_text(driver)[:400])
    return wait_after_captcha_submit(driver)


def wait_after_captcha_submit(driver, attempts=12, delay=0.5):
    image_captcha_hits = 0

    for _ in range(attempts):
        step = detect_flow_step(driver, timeout=1)
        logging.info("Post-captcha step check = %s url = %s", step, getattr(driver, "current_url", ""))

        if step in {"code", "password", "account_select", "profile_select", "profile_pin", "profile_pin_setup", "watch", "subscription_required", "skip_biometry", "skip_identification"}:
            return finish_after_login(driver)

        if step == "image_captcha":
            image_captcha_hits += 1
            if image_captcha_hits >= 3:
                return "image_captcha"
        elif step is not None:
            return finish_after_login(driver)

        sleep(delay)

    return finish_after_login(driver)


def detect_flow_step(driver, timeout=6):
    end_time = time() + timeout
    while time() < end_time:
        current_url = get_current_url(driver)
        if not current_url:
            return None

        if len(driver.window_handles) > 1:
            driver.switch_to.window(driver.window_handles[-1])
            current_url = get_current_url(driver)

        body_text = get_body_text(driver)

        if "Введите фразу с картинки" in body_text or "Введите символы" in body_text:
            return "image_captcha"

        if "auth/password" in current_url or visible_element_exists(driver, By.ID, "passp-field-passwd"):
            return "password"

        if is_account_selection_screen(driver, current_url, body_text):
            return "account_select"

        if is_profile_pin_setup_screen(driver, current_url, body_text):
            return "profile_pin_setup"

        if text_contains_any(body_text, ["для выхода из детского раздела"]) and has_visible_text_button(driver, ["Установить", "Не нужно"]):
            return "profile_pin_setup"

        if is_profile_pin_screen(current_url, body_text, driver):
            return "profile_pin"

        if "webauthn-reg/start" in current_url or "РҐРѕС‚РёС‚Рµ РІС…РѕРґРёС‚СЊ РїРѕ Р»РёС†Сѓ" in body_text:
            return "skip_biometry"

        if "identification-promo-start" in current_url or "РќРµ СЃРµР№С‡Р°СЃ" in body_text:
            return "skip_identification"

        visible_code_inputs = visible_elements_count(
            driver,
            By.XPATH,
            "//input[@type='tel' or @inputmode='numeric' or @inputmode='tel']",
        )
        if (
            "auth/code" in current_url
            or visible_element_exists(driver, By.ID, "passp-field-phoneCode")
            or "Введите код из пуш" in body_text
            or "код из пуш-уведомления" in body_text
            or "Проверьте пуш-уведомления" in body_text
            or visible_code_inputs >= 4
        ):
            return "code"

        if is_profile_selection_screen(current_url, body_text):
            return "profile_select"

        if (
            visible_element_exists(driver, By.ID, "passp-field-phone")
            or visible_element_exists(driver, By.CSS_SELECTOR, "input[name='phone']")
            or visible_element_exists(driver, By.CSS_SELECTOR, "input[type='tel']")
            or visible_element_exists(driver, By.XPATH, "//input[contains(@id, 'phone') and not(contains(@id, 'Code'))]")
            or "auth/add" in current_url
        ):
            return "phone_input"

        if "hd.kinopoisk.ru/film/" in current_url and is_subscription_required_page(driver):
            return "subscription_required"

        if is_watch_screen(driver, current_url, body_text):
            return "watch"

        sleep(0.5)

    return None


def normalize_account_text(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    ignored = {
        "Плюс",
        "Карты",
        "Семья",
        "Для входа в аккаунты с таким же номером отправим новый код",
        "Нет нужного аккаунта",
    }
    return " ".join(line for line in lines if line not in ignored).strip()


def is_account_text(text):
    if not text:
        return False
    ignored = {
        "Плюс",
        "Карты",
        "Семья",
        "Нет нужного аккаунта",
        "Выберите аккаунт",
        "Нашли несколько с этими данными",
        "Для входа в аккаунты с таким же номером отправим новый код",
    }
    if text in ignored:
        return False
    return "@" in text or "_" in text or "." in text


def get_account_cards(driver):
    marker_selectors = [
        (By.XPATH, "//*[contains(text(), '@')]"),
        (By.XPATH, "//*[contains(text(), '_')]"),
        (By.XPATH, "//*[contains(text(), '.')]"),
    ]

    cards = []
    seen = set()
    for by, value in marker_selectors:
        try:
            markers = [element for element in driver.find_elements(by, value) if element.is_displayed()]
        except WebDriverException:
            continue

        for marker in markers:
            try:
                marker_text = marker.text.strip()
                if not is_account_text(marker_text):
                    continue
                ancestors = marker.find_elements(
                    By.XPATH,
                    "./ancestor::*[self::button or self::a or @role='button' or contains(@class, 'Account') or contains(@class, 'account')]",
                )
                candidate = ancestors[-1] if ancestors else marker
                text = normalize_account_text(candidate.text)
                if not is_account_text(text) or text in seen:
                    continue
                seen.add(text)
                cards.append({"element": candidate, "text": text})
            except WebDriverException:
                continue

    try:
        cards.sort(key=lambda card: (card["element"].rect.get("y", 0), card["element"].rect.get("x", 0)))
    except WebDriverException:
        pass

    if cards:
        logging.info("Account cards detected: %s", [card["text"] for card in cards])
    return cards


def extract_accounts(driver):
    try:
        current_url = driver.current_url
        if "/profiles" in current_url:
            return []
        if "passport.yandex.ru" not in current_url or "auth/suggest" not in current_url:
            return []
    except WebDriverException:
        pass

    cards = get_account_cards(driver)
    accounts = [{"index": index, "label": f"{index + 1}. {card['text'][:60]}"} for index, card in enumerate(cards)]
    if accounts:
        logging.info("Accounts extracted: %s", accounts)
        return accounts
    return []


def select_account_by_index(driver, account_index):
    cards = get_account_cards(driver)
    if 0 <= account_index < len(cards):
        element = cards[account_index]["element"]
        try:
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
            element.click()
            logging.info("Selected account index: %s", account_index)
            return True
        except WebDriverException:
            try:
                driver.execute_script("arguments[0].click();", element)
                logging.info("Selected account index by JS: %s", account_index)
                return True
            except WebDriverException:
                return False
    return False


def select_main_profile(driver):
    click_any_text_button(driver, ["Больше не спрашивать"], timeout=1)

    dismiss_selectors = [
        (By.XPATH, "//button[contains(., 'Больше не спрашивать')]"),
        (By.XPATH, "//*[contains(@class, 'tooltip')]//button"),
        (By.XPATH, "//*[@aria-label='Закрыть']"),
    ]

    for by, value in dismiss_selectors:
        try:
            element = WebDriverWait(driver, 1).until(EC.element_to_be_clickable((by, value)))
            driver.execute_script("arguments[0].click();", element)
            sleep(0.2)
        except Exception:
            continue

    selectors = [
        (
            By.XPATH,
            "//*[contains(text(), 'Администратор')]/ancestor::*[@role='button' or self::button or self::a or contains(@class, 'profile')][1]",
        ),
        (By.XPATH, "//div[contains(@class, 'profile')][1]"),
        (By.XPATH, "//*[contains(text(), 'Администратор')]/ancestor::div[1]"),
    ]

    for by, value in selectors:
        try:
            profile = WebDriverWait(driver, 5).until(EC.presence_of_element_located((by, value)))
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", profile)
            try:
                profile.click()
            except Exception:
                driver.execute_script("arguments[0].click();", profile)
            return True
        except Exception:
            continue
    return False


def enter_profile_pin(driver, pin_code):
    selectors = [
        (By.CSS_SELECTOR, "input[aria-label='Введите пин-код']"),
        (By.CSS_SELECTOR, "input[aria-label='Введите PIN-код']"),
        (By.CSS_SELECTOR, "input[inputmode='numeric'][maxlength='1']"),
    ]

    digits = [digit for digit in pin_code if digit.isdigit()][:4]
    if len(digits) < 4:
        return False

    for by, value in selectors:
        try:
            pin_inputs = WebDriverWait(driver, 6).until(EC.presence_of_all_elements_located((by, value)))
            pin_inputs = [element for element in pin_inputs if element.is_displayed()]
            if len(pin_inputs) < 4:
                continue

            first_input = pin_inputs[0]
            try:
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", first_input)
                driver.execute_script("arguments[0].focus();", first_input)
                first_input.click()
            except Exception:
                try:
                    driver.execute_script("arguments[0].click();", first_input)
                except Exception:
                    pass

            typed = False
            try:
                for digit in digits:
                    active_element = driver.switch_to.active_element
                    active_element.send_keys(digit)
                    sleep(0.12)
                typed = True
            except Exception:
                typed = False

            if not typed:
                for index, digit in enumerate(digits):
                    driver.execute_script(
                        """
                        const input = arguments[0];
                        const value = arguments[1];
                        input.focus();
                        input.value = '';
                        input.dispatchEvent(new Event('input', { bubbles: true }));
                        input.value = value;
                        input.dispatchEvent(new Event('input', { bubbles: true }));
                        input.dispatchEvent(new Event('change', { bubbles: true }));
                        """,
                        pin_inputs[index],
                        digit,
                    )
                    sleep(0.05)

            sleep(0.5)
            if detect_flow_step(driver, timeout=1) != "profile_pin":
                return True

            current_values = []
            try:
                current_values = [element.get_attribute("value") for element in pin_inputs[:4]]
                logging.info("PIN values after typing = %s", current_values)
            except Exception:
                pass

            if all((value or "") == digit for value, digit in zip(current_values, digits)):
                logging.info("PIN fully typed but modal still open.")

            WebDriverWait(driver, 3).until_not(EC.presence_of_element_located((by, value)))
            return True
        except Exception:
            continue

    return False


def skip_profile_pin_setup(driver):
    if click_any_text_button(driver, ["Не нужно"], timeout=2):
        sleep(0.5)
        return True
    return False


def finish_after_login(driver, profile_pin=None):
    for _ in range(12):
        step = detect_flow_step(driver, timeout=2)
        logging.info("Finish after login: step = %s url = %s", step, driver.current_url)

        if step == "account_select":
            return "account_select"
        if step == "skip_biometry":
            if not click_any_text_button(driver, ["Напомнить позже", "Не сейчас"]):
                return None
        elif step == "skip_identification":
            if not click_any_text_button(driver, ["Не сейчас", "Напомнить позже"]):
                return None
        elif step == "profile_select":
            if not select_main_profile(driver):
                return None
        elif step == "profile_pin":
            if not profile_pin:
                return "profile_pin"
            if not enter_profile_pin(driver, profile_pin):
                return None
        elif step == "profile_pin_setup":
            return "profile_pin_setup"
        elif step == "watch":
            if click_watch_button(driver):
                return "watch"
            return None
        elif step == "subscription_required":
            return "subscription_required"
        elif step == "image_captcha":
            return "image_captcha"
        elif step in {"password", "code"}:
            return step
        else:
            current_url = get_current_url(driver)
            body_text = get_body_text(driver)

            if is_subscription_required_page(driver):
                return "subscription_required"
            if is_watch_screen(driver, current_url, body_text):
                if click_watch_button(driver):
                    return "watch"
                return None

            accounts = extract_accounts(driver)
            if accounts:
                return "account_select"
            return None

        sleep(0.5)
    return None


def open_film(url):
    options = webdriver.ChromeOptions()
    options.add_argument(f"user-agent={uas()['user-agent']}")
    options.add_argument("--window-size=1400,1000")
    options.add_argument("--lang=ru-RU")
    driver = webdriver.Chrome(options=options)
    driver.maximize_window()
    driver.get(url)
    logging.info("Site loaded.")
    wait_document_ready(driver)

    if not captcha(driver):
        return driver

    window_promo(driver)
    click_watch_button(driver)
    detect_flow_step(driver, timeout=6)
    return driver


def log_in_phone(driver, phone):
    try:
        logging.info("Phone login: starting.")
        if len(driver.window_handles) > 1:
            driver.switch_to.window(driver.window_handles[-1])
            logging.info("Phone login: switched to latest window.")

        page_state = detect_flow_step(driver, timeout=3)
        logging.info("Phone login: detected page state = %s", page_state)
        if page_state != "phone_input":
            try:
                logging.info("Phone login: trying to click phone auth switch.")
                WebDriverWait(driver, 2).until(
                    EC.element_to_be_clickable((By.CSS_SELECTOR, '[data-type=\"phone\"]'))
                ).click()
                logging.info("Phone login: phone auth switch clicked.")
            except TimeoutException:
                logging.info("Phone login: phone auth switch not found.")

        wait_document_ready(driver, timeout=8)
        phone_input, found_by = find_phone_input(driver, timeout=8)
        logging.info("Phone login: phone input found by %s.", found_by)

        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", phone_input)
        phone_input.click()
        try:
            phone_input.clear()
        except Exception:
            pass

        try:
            phone_input.send_keys(phone)
        except Exception:
            driver.execute_script(
                """
                const input = arguments[0];
                const value = arguments[1];
                input.focus();
                input.value = '';
                input.dispatchEvent(new Event('input', { bubbles: true }));
                input.value = value;
                input.dispatchEvent(new Event('input', { bubbles: true }));
                input.dispatchEvent(new Event('change', { bubbles: true }));
                """,
                phone_input,
                phone,
            )

        try:
            logging.info("Phone login: input value after typing = %s", phone_input.get_attribute("value"))
        except Exception:
            pass

        try:
            phone_input.send_keys(Keys.ENTER)
        except Exception:
            pass

        logging.info("Phone login: ENTER pressed.")
        click_phone_submit(driver)
        transitioned = wait_for_post_phone_transition(driver, timeout=8)
        logging.info("Phone login: post-phone transition = %s", transitioned)
        logging.info("Phone login: current url after ENTER = %s", driver.current_url)
        logging.info("Phone login: body after submit = %s", get_body_text(driver)[:400])

        next_step = detect_flow_step(driver, timeout=8)
        if not next_step and extract_accounts(driver):
            next_step = "account_select"
        logging.info("Phone login: next step = %s", next_step)
        return next_step
    except Exception as e:
        try:
            logging.error("Phone login failed on url: %s", driver.current_url)
        except Exception:
            pass
        logging.error("Phone login error: %s", e)
        return None


def submit_phone_password(driver, passw):
    try:
        password = WebDriverWait(driver, 8).until(
            EC.visibility_of_element_located((By.ID, "passp-field-passwd"))
        )
        password.send_keys(passw + Keys.ENTER)
        return finish_after_login(driver)
    except Exception as e:
        logging.error("Password submit error: %s", e)
        return None


def login_code_phone(driver, code_phone):
    try:
        if len(driver.window_handles) > 1:
            driver.switch_to.window(driver.window_handles[-1])

        wait_document_ready(driver, timeout=8)
        code_inputs = find_code_inputs(driver, timeout=8)
        logging.info("Phone code: found %s visible code inputs.", len(code_inputs))

        if len(code_inputs) == 1:
            code_inputs[0].click()
            code_inputs[0].send_keys(code_phone + Keys.ENTER)
        else:
            digits = [digit for digit in code_phone if digit.isdigit()]
            for index, digit in enumerate(digits):
                if index >= len(code_inputs):
                    break
                current_inputs = [element for element in find_code_inputs(driver, timeout=2) if element.is_displayed()]
                target_input = current_inputs[index]
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", target_input)
                target_input.click()
                try:
                    target_input.clear()
                except Exception:
                    pass
                target_input.send_keys(digit)
                sleep(0.1)

        transitioned = wait_for_post_code_transition(driver, timeout=12)
        logging.info("Phone code: post-code transition = %s", transitioned)
        logging.info("Phone code: current url after submit = %s", driver.current_url)
        logging.info("Phone code: body after submit = %s", get_body_text(driver)[:400])

        next_step = finish_after_login(driver)
        if next_step == "code":
            for _ in range(6):
                sleep(0.5)
                next_step = finish_after_login(driver)
                if next_step != "code":
                    break
        if not next_step and extract_accounts(driver):
            next_step = "account_select"
        logging.info("Phone code: next step = %s", next_step)
        return next_step
    except Exception as e:
        logging.error("Phone code error: %s", e)
        return None


def submit_profile_pin(driver, profile_pin):
    if not enter_profile_pin(driver, profile_pin):
        if detect_flow_step(driver, timeout=1) == "profile_pin":
            return "profile_pin"
        return None
    next_step = finish_after_login(driver, profile_pin=profile_pin)
    if next_step is None:
        sleep(1)
        next_step = finish_after_login(driver, profile_pin=profile_pin)
        if next_step is None and detect_flow_step(driver, timeout=1) == "profile_pin":
            return "profile_pin"
    return next_step


def continue_with_selected_account(driver, account_index):
    if not select_account_by_index(driver, account_index):
        return None
    next_step = None
    for _ in range(8):
        sleep(0.5)
        next_step = finish_after_login(driver)
        if next_step is not None:
            break
    if next_step is None:
        try:
            current_url = driver.current_url
        except WebDriverException:
            return None
        if "/profiles" in current_url:
            logging.info("Continue after account: forcing profile flow on %s", current_url)
            return finish_after_login(driver)
    return next_step


def recover_after_account_select(driver):
    for _ in range(8):
        try:
            current_url = driver.current_url
        except WebDriverException:
            return None

        if "/profiles" in current_url:
            logging.info("Recover after account select on profiles page: %s", current_url)
            return finish_after_login(driver)

        step = detect_flow_step(driver, timeout=1)
        if step is not None:
            return step
        sleep(0.5)
    return None


def continue_after_manual_step(driver):
    return wait_after_captcha_submit(driver, attempts=10, delay=0.5)


def log_in_mail(driver, mail_cl, passw):
    try:
        driver.find_element(By.CSS_SELECTOR, '[data-type=\"login\"]').click()
        mail = driver.find_element(By.NAME, "login")
        mail.send_keys(mail_cl + Keys.ENTER)
        WebDriverWait(driver, 10).until(
            EC.visibility_of_element_located((By.CSS_SELECTOR, "[aria-live='polite']"))
        )
        return False
    except TimeoutException:
        password = driver.find_element(By.ID, "passp-field-passwd")
        password.send_keys(passw + Keys.ENTER)
        return True


def login_code_mail(driver, code_phone_mail):
    try:
        onecode = WebDriverWait(driver, 10).until(
            EC.visibility_of_element_located((By.ID, "passp-field-phoneCode"))
        )
        onecode.send_keys(code_phone_mail + Keys.ENTER)
        first_li = WebDriverWait(driver, 10).until(
            EC.visibility_of_element_located((By.CLASS_NAME, "styles_item__uCZL8"))
        )
        first_li.click()
        click_watch_button(driver)
    except Exception as e:
        logging.error("Mail code login error: %s", e)
