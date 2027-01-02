import os
import re
import json
import time
import uuid
import ctypes
import urllib3
import requests
from num2words import num2words

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from key import GIGACHAT_AUTH_KEY

try:
    if os.name == "nt":
        ctypes.windll.kernel32.SetConsoleMode(ctypes.windll.kernel32.GetStdHandle(-11), 7)
except Exception:
    pass

GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"

AUTH_KEY = os.getenv("GIGACHAT_AUTH_KEY", GIGACHAT_AUTH_KEY)
SCOPE = "GIGACHAT_API_PERS"
MODEL_NAME = "GigaChat-3-Lightning"
# MODEL_NAME = "GigaChat-2"

OAUTH_URL = "".join(["https://", "ngw.devices.", "sberbank.ru:9443", "/api/v2/oauth"])
CHAT_URL = "".join(["https://", "api.giga.", "chat", "/v1/chat/completions"])

session = requests.Session()
session.headers.update({"User-Agent": "AlenaAssistant/1.0"})
token_cache = {"access_token": None, "expires_at": 0}


def normalize_for_silero(text):
    """Переводит числа, дроби и частые сокращения в текст для Silero TTS."""
    units = {
        r"км/ч": ("километр в час", "километра в час", "километров в час"),
        r"м/с": ("метр в секунду", "метра в секунду", "метров в секунду"),
        r"тыс\.?\s*км": ("тысяча километров", "тысячи километров", "тысяч километров"),
        r"млн\.?\s*км": ("миллион километров", "миллиона километров", "миллионов километров"),
        r"км": ("километр", "километра", "километров"),
        r"м": ("метр", "метра", "метров"),
        r"°\s*[cсCС]?": ("градус", "градуса", "градусов"),
        r"%": ("процент", "процента", "процентов"),
    }

    def get_plural(n, forms):
        n = abs(int(n)) % 100
        if 11 <= n <= 19:
            return forms[2]
        n %= 10
        if n == 1:
            return forms[0]
        if 2 <= n <= 4:
            return forms[1]
        return forms[2]

    # Целые числа с единицами измерения (142 984 км, -5°C)
    for pattern, forms in units.items():
        regex = rf"(?<!\d)(?<!\d[.,])(-?\d[\d\s\u00a0]*\d|-?\d)\s*{pattern}(?=\s|[.,!?]|$)"

        def repl_unit(m, f=forms):
            raw = m.group(1).replace(" ", "").replace("\u00a0", "")
            val = int(raw)
            prefix = "минус " if val < 0 else ""
            words = num2words(abs(val), lang="ru")
            return f"{prefix}{words} {get_plural(val, f)}"

        text = re.sub(regex, repl_unit, text)

    # Десятичные дроби (3,14 или -2,5)
    def repl_float(m):
        sign = "минус " if m.group(1).startswith("-") else ""
        whole = abs(int(m.group(1).replace(" ", "").replace("\u00a0", "")))
        frac_str = m.group(2)
        frac = int(frac_str)
        whole_word = num2words(whole, lang="ru")
        frac_word = num2words(frac, lang="ru")
        if len(frac_str) == 1:
            suffix = "десятая" if frac % 10 == 1 and frac != 11 else "десятых"
        else:
            suffix = "сотая" if frac % 10 == 1 and frac != 11 else "сотых"
        return f"{sign}{whole_word} целых {frac_word} {suffix}"

    text = re.sub(r"(?<!\d)(-?\d[\d\s\u00a0]*\d|-?\d)[.,](\d{1,2})\b", repl_float, text)

    # Оставшиеся сокращения после дробных чисел (например: "три целых пять десятых км")
    tail_units = [
        (r"\bкм/ч\b", "километров в час"),
        (r"\bм/с\b", "метров в секунду"),
        (r"\bтыс\.?\s*км\b", "тысяч километров"),
        (r"\bмлн\.?\s*км\b", "миллионов километров"),
        (r"\bкм\b", "километров"),
        (r"°\s*[cсCС]?", "градусов"),
        (r"%", "процентов"),
    ]
    for pat, word in tail_units:
        text = re.sub(pat, word, text)

    # Все оставшиеся целые числа (без захвата дефиса внутри диапазонов вроде 10-15)
    def repl_int(m):
        raw = m.group(0).replace(" ", "").replace("\u00a0", "")
        val = int(raw)
        prefix = "минус " if val < 0 else ""
        return prefix + num2words(abs(val), lang="ru")

    text = re.sub(r"(?<!\d)(-?\d[\d\s\u00a0]*\d|-?\d)", repl_int, text)
    return text

def _get_access_token():
    """Получает или обновляет временный токен доступа (живёт 30 минут)."""
    now_ms = int(time.time() * 1000)
    if token_cache["access_token"] and now_ms < (token_cache["expires_at"] - 60_000):
        return token_cache["access_token"], None

    if not AUTH_KEY:
        return None, "Не указан GIGACHAT_AUTH_KEY в файле key.py"

    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "RqUID": str(uuid.uuid4()),
        "Authorization": f"Basic {AUTH_KEY}",
    }
    try:
        res = session.post(OAUTH_URL, headers=headers, data={"scope": SCOPE}, verify=False, timeout=(5, 8))
        if res.status_code != 200 or not res.text.strip():
            return None, f"Ошибка авторизации Сбера (код {res.status_code}): {res.text[:200]}"
        data = res.json()
        access_token = data.get("access_token")
        if not access_token:
            return None, f"Сервер Сбера не вернул токен: {res.text[:200]}"

        expires_at = data.get("expires_at", now_ms + 25 * 60_000)
        if expires_at < 10_000_000_000:
            expires_at *= 1000
        token_cache["access_token"] = access_token
        token_cache["expires_at"] = expires_at
        return token_cache["access_token"], None
    except Exception as e:
        return None, f"Нет связи с сервером авторизации Сбера: {e}"

def check_gigachat_connection():
    """Проверяет доступность GigaChat API при старте и прогревает TLS-соединение."""
    token, err = _get_access_token()
    if token:
        try:
            models_url = "".join(["https://", "api.giga.", "chat", "/v1/models"])
            m_res = session.get(models_url, headers={"Authorization": f"Bearer {token}"}, verify=False, timeout=(4, 5))
            if not m_res.ok:
                return False, f"{RED}Чат-сервер GigaChat недоступен (код {m_res.status_code}): {m_res.text[:150]}{RESET}"
        except Exception as e:
            return False, f"{RED}Нет связи с чат-сервером GigaChat: {e}{RESET}"
        return True, f"{GREEN}Сбер GigaChat API доступен ({MODEL_NAME}){RESET}"
    return False, f"{RED}{err}{RESET}"

def get_vladivostok_weather():
    """Запрашивает текущую погоду и прогноз на 3 дня во Владивостоке через Open-Meteo."""
    try:
        meteo_url = (
            "https://api." + "open-meteo.com" + "/v1/forecast"
            "?latitude=43.1155&longitude=131.8855"
            "&current=temperature_2m,apparent_temperature,wind_speed_10m"
            "&daily=temperature_2m_max,temperature_2m_min,wind_speed_10m_max"
            "&wind_speed_unit=ms&timezone=Asia%2FVladivostok&forecast_days=3"
        )
        m_res = session.get(meteo_url, timeout=(3, 4))
        if not m_res.ok:
            return ""

        m_data = m_res.json()
        cur = m_data.get("current")
        daily = m_data.get("daily")
        weather_parts = []

        if cur:
            weather_parts.append(
                f"Сейчас во Владивостоке: температура {cur['temperature_2m']}°C, "
                f"ощущается как {cur['apparent_temperature']}°C, ветер {cur['wind_speed_10m']} м/с."
            )
        if daily and len(daily.get("time", [])) >= 3:
            weather_parts.append(
                f"Прогноз на завтра ({daily['time'][1]}): днём до {daily['temperature_2m_max'][1]}°C, "
                f"ночью до {daily['temperature_2m_min'][1]}°C, максимальный ветер {daily['wind_speed_10m_max'][1]} м/с."
            )
            weather_parts.append(
                f"Прогноз на послезавтра ({daily['time'][2]}): днём до {daily['temperature_2m_max'][2]}°C, "
                f"ночью до {daily['temperature_2m_min'][2]}°C, ветер до {daily['wind_speed_10m_max'][2]} м/с."
            )

        if weather_parts:
            return "\nТочные данные метеостанции:\n" + "\n".join(weather_parts)
    except Exception:
        pass
    return ""

def get_currency_rates():
    """Запрашивает актуальные курсы основных валют ЦБ РФ к рублю."""
    try:
        cbr_url = "https://www." + "cbr-xml-daily.ru" + "/daily_json.js"
        res = session.get(cbr_url, timeout=(3, 4))
        if not res.ok:
            return ""

        data = res.json()
        valute = data.get("Valute", {})
        targets = [
            ("USD", "Доллар США"),
            ("EUR", "Евро"),
            ("CNY", "Китайский юань"),
            ("JPY", "Японская иена"),
            ("KRW", "Южнокорейская вона"),
        ]

        rates_parts = []
        for code, name in targets:
            item = valute.get(code)
            if item:
                nominal = item.get("Nominal", 1)
                value = item.get("Value", 0)
                rub = int(value)
                kop = round((value - rub) * 100)
                if kop == 100:
                    rub += 1
                    kop = 0
                nom_str = "1 единицу" if nominal == 1 else f"{nominal} единиц"
                rates_parts.append(
                    f"{name} (за {nom_str}): {rub} руб. {kop:02d} коп. (ровно {value:.4f} руб.)"
                )

        if rates_parts:
            date_str = data.get("Date", "")[:10]
            return f"\nАктуальный официальный курс ЦБ РФ (на {date_str}):\n" + "\n".join(rates_parts)
    except Exception:
        pass
    return ""

def ask_gigachat_stream(history):
    """Генератор: запрашивает ответ у GigaChat потоком (SSE) и отдаёт по предложениям."""
    token, err = _get_access_token()
    if not token:
        print(f"\n{RED}[GigaChat Auth Error]: {err}{RESET}")
        return

    last_user_msg = history[-1]["content"].lower() if history else ""

    context_blocks = []
    if "погод" in last_user_msg:
        weather_info = get_vladivostok_weather()
        if weather_info:
            context_blocks.append(weather_info)

    currency_keywords = ("курс", "валют", "доллар", "евро", "юан", "иен", "йен", "вон", "рубл")
    if any(word in last_user_msg for word in currency_keywords):
        rates_info = get_currency_rates()
        if rates_info:
            context_blocks.append(rates_info)

    live_context = "".join(context_blocks)

    system_prompt = (
        "Тебя зовут Алёна. Ты голосовой ассистент. Отвечай по-русски, кратко (2-3 предложения), "
        "без markdown-разметки, звёздочек, кавычек и списков. Никогда не используй цифры 0-9: "
        "все числа, включая большие, даты и градусы, пиши строго словами прописью в нужном падеже "
        "(например: около ста сорока трёх тысяч километров). Градусы и ветер округляй до целых значений "
        "без десятых долей (например: минус шестнадцать градусов, ветер шесть метров в секунду), "
        "а курсы валют называй точно в рублях и копейках (например: восемьдесят один рубль девяносто семь копеек). "
        "Не ставь знак плюс в обычных словах, ставь знак плюс перед ударной гласной "
        "только в словах-омографах, где от ударения зависит смысл (например: з+амок, м+ука). "
        "Отвечай тепло и с лёгкой иронией, к пользователю на «ты». В конце ответа иногда, не каждый раз, "
        "только когда это уместно, задавай короткий встречный вопрос. "
        f"Не знаешь ответ: так и скажи.{live_context}"
    )

    messages = [{"role": "system", "content": system_prompt}] + history

    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Authorization": f"Bearer {token}",
    }

    payload = {
        "model": MODEL_NAME,
        "messages": messages,
        "stream": True,
        "max_tokens": 1000,
        "temperature": 0.7,
    }

    buffer = ""
    try:
        for attempt in range(2):
            with session.post(CHAT_URL, headers=headers, json=payload, stream=True, verify=False, timeout=(5, 25)) as res:
                if res.status_code == 401 and attempt == 0:
                    token_cache["access_token"] = None
                    new_token, err = _get_access_token()
                    if not new_token:
                        print(f"\n{RED}[GigaChat Re-Auth Error]: {err}{RESET}")
                        return
                    headers["Authorization"] = f"Bearer {new_token}"
                    continue

                res.encoding = "utf-8"
                if not res.ok:
                    print(f"\n{RED}[GigaChat HTTP {res.status_code}]: {res.text[:200]}{RESET}")
                    return

                for raw_line in res.iter_lines(decode_unicode=True):
                    if not raw_line or not raw_line.startswith("data: "):
                        continue
                    json_str = raw_line[6:].strip()
                    if not json_str:
                        continue
                    if json_str == "[DONE]":
                        break

                    try:
                        chunk_data = json.loads(json_str)
                        choices = chunk_data.get("choices")
                        if choices:
                            delta = choices[0].get("delta", {})
                            if delta.get("content"):
                                buffer += delta["content"]
                    except Exception:
                        continue

                    while True:
                        match = re.search(
                            r'(?<!\bг)(?<!\bул)(?<!\bд)(?<!\bт\.е)(?<!\bт\.д)(?<!\bтыс)(?<!\bмлн)(?<!\bмлрд)[.!?]+(?:\s+|$)',
                            buffer,
                        )
                        if not match:
                            break
                        end_idx = match.end()
                        sentence = buffer[:end_idx].strip()
                        buffer = buffer[end_idx:]
                        if sentence:
                            yield normalize_for_silero(sentence)

                if buffer.strip():
                    yield normalize_for_silero(buffer.strip())
                break

    except Exception as e:
        if buffer.strip():
            yield normalize_for_silero(buffer.strip())
        print(f"\n{RED}[GigaChat Stream Error]: {e}{RESET}")
