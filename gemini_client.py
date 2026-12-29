import os
import re
import json
import ctypes
import requests
from key import API_KEY

# Безопасно включаем поддержку цветного вывода в терминале Windows
try:
    if os.name == "nt":
        ctypes.windll.kernel32.SetConsoleMode(ctypes.windll.kernel32.GetStdHandle(-11), 7)
except Exception:
    pass

GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", API_KEY)

MODEL_NAME = "gemini-3.5-flash-lite"
BASE_MODEL_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL_NAME}"

SENTENCE_SPLIT_RE = re.compile(r'(?<!\bг)(?<!\bул)(?<!\bд)(?<!\bт\.е)(?<!\bт\.д)[.!?]+(?:\s+|$)')

# Переиспользуем TCP/TLS соединение для ускорения повторных запросов
session = requests.Session()
session.headers.update({"User-Agent": "AlenaAssistant/1.0"})


def check_gemini_connection():
    """Проверяет доступность Gemini API при старте и прогревает TLS-соединение."""
    if not GEMINI_API_KEY:
        return False, f"{RED}Ошибка: не указан ключ GEMINI_API_KEY в файле key.py.{RESET}"
    try:
        url = f"{BASE_MODEL_URL}?key={GEMINI_API_KEY}"
        res = session.get(url, timeout=(4, 5))
        if res.status_code == 200:
            return True, f"{GREEN}Google Gemini API доступен ({MODEL_NAME}){RESET}"
        try:
            err_msg = res.json().get("error", {}).get("message", f"код {res.status_code}")
        except Exception:
            err_msg = f"код {res.status_code}"
        return False, f"{RED}Google отклонил запрос: {err_msg}{RESET}"
    except Exception as e:
        return False, f"{RED}Нет связи с серверами Google: {e}{RESET}"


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
                if nominal == 1:
                    rates_parts.append(f"{name}: {value:.2f} руб.")
                else:
                    rates_parts.append(f"{nominal} {name}: {value:.2f} руб.")

        if rates_parts:
            date_str = data.get("Date", "")[:10]
            return f"\nАктуальный официальный курс ЦБ РФ (на {date_str}):\n" + "\n".join(rates_parts)
    except Exception:
        pass
    return ""

def ask_gemini_stream(history):
    """Генератор: запрашивает ответ потоком (SSE) и отдаёт его по мере готовности предложений."""
    if not GEMINI_API_KEY:
        print(f"\n{RED}[Gemini Error]: Не указан GEMINI_API_KEY{RESET}")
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

    contents = [
        {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
        for m in history
    ]

    system_prompt = (
        "Тебя зовут Алёна. Ты голосовой ассистент. Отвечай по-русски, кратко (2-3 предложения), "
        "без markdown-разметки, звёздочек, кавычек и списков. Все числа и градусы пиши словами прописью: "
        "градусы и ветер округляй до целых значений без десятых долей (например: минус шестнадцать градусов, "
        "ветер шесть метров в секунду), а курсы валют называй точно в рублях и копейках "
        "(например: восемьдесят один рубль девяносто семь копеек). "
        "Не ставь знак плюс в обычных словах, ставь знак плюс перед ударной гласной "
        "только в словах-омографах, где от ударения зависит смысл (например: з+амок, м+ука). "
        "Отвечай тепло и с лёгкой иронией, к пользователю на «ты». В конце ответа иногда, не каждый раз, "
        "только когда это уместно, задавай короткий встречный вопрос. "
        f"Не знаешь ответ: так и скажи.{live_context}"
    )

    url = f"{BASE_MODEL_URL}:streamGenerateContent?alt=sse&key={GEMINI_API_KEY}"

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {
            "maxOutputTokens": 1000,
            "temperature": 0.7
        }
    }

    buffer = ""
    try:
        with session.post(url, json=payload, stream=True, timeout=(5, 25)) as res:
            res.encoding = "utf-8"
            if not res.ok:
                try:
                    err_msg = res.json().get("error", {}).get("message", res.status_code)
                except Exception:
                    err_msg = res.status_code
                print(f"\n{RED}[Gemini HTTP {res.status_code}]: {err_msg}{RESET}")
                return

            for raw_line in res.iter_lines(decode_unicode=True):
                if not raw_line or not raw_line.startswith("data: "):
                    continue
                json_str = raw_line[6:].strip()
                if not json_str or json_str == "[DONE]":
                    continue

                try:
                    chunk_data = json.loads(json_str)
                    candidates = chunk_data.get("candidates")
                    if candidates:
                        cand = candidates[0]
                        parts = cand.get("content", {}).get("parts", [])
                        for p in parts:
                            if not p.get("thought") and "text" in p:
                                buffer += p["text"]
                        finish_reason = cand.get("finishReason")
                        if finish_reason and finish_reason not in ("STOP", "MAX_TOKENS"):
                            print(f"\n{RED}[Gemini Finish Reason]: {finish_reason}{RESET}")
                except Exception:
                    continue

                while True:
                    match = SENTENCE_SPLIT_RE.search(buffer)
                    if not match:
                        break
                    end_idx = match.end()
                    sentence = buffer[:end_idx].strip()
                    buffer = buffer[end_idx:]
                    if sentence:
                        yield sentence

            if buffer.strip():
                yield buffer.strip()

    except Exception as e:
        if buffer.strip():
            yield buffer.strip()
        print(f"\n{RED}[Gemini Stream Error]: {e}{RESET}")
