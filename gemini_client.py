import os
import re
import json
import ctypes
import requests
from key import API_KEY

# Включаем поддержку цветного вывода в терминале Windows через WinAPI
ctypes.windll.kernel32.SetConsoleMode(ctypes.windll.kernel32.GetStdHandle(-11), 7)
GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"

# Ключ Gemini API
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", API_KEY)

MODEL_NAME = "gemini-3.5-flash-lite"
BASE_MODEL_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL_NAME}"

# Переиспользуем TCP/TLS соединение для ускорения повторных запросов
session = requests.Session()

# Проверка доступа к Gemini
def check_gemini_connection():
    if not GEMINI_API_KEY:
        return False, f"{RED}Ошибка: не указан ключ GEMINI_API_KEY в файле key.py.{RESET}"
    try:
        # Лёгкий запрос метаданных модели без генерации текста
        url = f"{BASE_MODEL_URL}?key={GEMINI_API_KEY}"
        res = session.get(url, timeout=3)  # ждать 3 сек.
        if res.status_code == 200:
            return True, f"{GREEN}Google Gemini API доступен{RESET}"
        data = res.json()
        err_msg = data.get("error", {}).get("message", f"код {res.status_code}")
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
        m_res = session.get(meteo_url, timeout=3)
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

def ask_gemini_stream(history):
    """Генератор: запрашивает ответ потоком (SSE) и отдаёт его по мере готовности предложений."""
    last_user_msg = history[-1]["content"].lower()
    live_context = get_vladivostok_weather() if "погод" in last_user_msg else ""

    contents = [
        {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
        for m in history
    ]

    system_prompt = (
        "Тебя зовут Алёна. Ты голосовой ассистент. Отвечай по-русски, кратко (2-3 предложения), "
        "без markdown-разметки, звёздочек, кавычек и списков. Все числа и градусы пиши словами прописью "
        "и округляй до целых значений без десятых долей (например: минус шестнадцать градусов, "
        "ветер шесть метров в секунду). Не ставь знак плюс в обычных словах, ставь знак плюс перед "
        "ударной гласной только в словах-омографах, где от ударения зависит смысл (например: з+амок, м+ука). "
        "Отвечай тепло и с лёгкой иронией, к пользователю на «ты». В конце ответа иногда, не каждый раз, "
        "только когда это уместно, задавай короткий встречный вопрос. "
        f"Не знаешь ответ: так и скажи.{live_context}"
    )

    # Собираем полный URL к модели gemini без искажений
    url = f"{BASE_MODEL_URL}:streamGenerateContent?alt=sse&key={GEMINI_API_KEY}"

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {
            "maxOutputTokens": 500,
            "temperature": 0.7
        }
    }

    buffer = ""
    try:
        with session.post(url, json=payload, stream=True, timeout=15) as res:
            res.encoding = "utf-8"
            if not res.ok:
                try:
                    err_msg = res.json().get("error", {}).get("message", res.status_code)
                except Exception:
                    err_msg = res.status_code
                yield f"Ошибка Google: {err_msg}"
                return

            for raw_line in res.iter_lines(decode_unicode=True):
                if not raw_line or not raw_line.startswith("data: "):
                    continue
                json_str = raw_line[6:].strip()
                if not json_str or json_str == "[DONE]":
                    continue

                try:
                    chunk_data = json.loads(json_str)
                    parts = chunk_data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    for p in parts:
                        if not p.get("thought") and "text" in p:
                            buffer += p["text"]
                except Exception:
                    continue

                # Как только в буфере накопилось законченное предложение — отдаём его на озвучку
                while True:
                    match = re.search(r'[.!?]+(?:\s+|$)', buffer)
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
        yield f"Ошибка связи с нейросетью: {e}"
