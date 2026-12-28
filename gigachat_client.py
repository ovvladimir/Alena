import os
import re
import json
import time
import uuid
import ctypes
import urllib3
import requests

# Отключаем предупреждения об отсутствии сертификата Минцифры в стандартном хранилище Python
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from key import GIGACHAT_AUTH_KEY

# Включаем поддержку цветного вывода в терминале Windows через WinAPI
ctypes.windll.kernel32.SetConsoleMode(ctypes.windll.kernel32.GetStdHandle(-11), 7)
GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"

AUTH_KEY = os.getenv("GIGACHAT_AUTH_KEY", GIGACHAT_AUTH_KEY)
SCOPE = "GIGACHAT_API_PERS"  # Для физлиц (Freemium)
MODEL_NAME = "GigaChat-2"    # Быстрая модель; можно поменять на "GigaChat-2-Pro" или "GigaChat-3-Ultra"

OAUTH_URL = "".join(["https://", "ngw.devices.", "sberbank.ru:9443", "/api/v2/oauth"])
CHAT_URL = "".join(["https://", "gigachat.devices.", "sberbank.ru", "/api/v1/chat/completions"])

session = requests.Session()
token_cache = {"access_token": None, "expires_at": 0}


def _get_access_token():
    """Получает или обновляет временный токен доступа (живёт 30 минут)."""
    now_ms = int(time.time() * 1000)
    # Обновляем токен за 60 секунд до истечения срока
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
        res = session.post(OAUTH_URL, headers=headers, data={"scope": SCOPE}, verify=False, timeout=8)
        if res.status_code != 200 or not res.text.strip():
            return None, f"Ошибка авторизации Сбера (код {res.status_code}, пустой ответ): {res.text[:200]}"
        data = res.json()
        token_cache["access_token"] = data["access_token"]
        token_cache["expires_at"] = data.get("expires_at", now_ms + 25 * 60_000)
        return token_cache["access_token"], None
    except Exception as e:
        return None, f"Нет связи с сервером авторизации Сбера: {e}"

def check_gigachat_connection():
    """Проверяет доступность GigaChat API при старте и заранее открывает TLS-соединение с чат-сервером."""
    token, err = _get_access_token()
    if token:
        try:
            models_url = "".join(["https://", "gigachat.devices.", "sberbank.ru", "/api/v1/models"])
            session.get(models_url, headers={"Authorization": f"Bearer {token}"}, verify=False, timeout=3)
        except Exception:
            pass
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


def ask_gigachat_stream(history):
    """Генератор: запрашивает ответ у GigaChat потоком (SSE) и отдаёт по предложениям."""
    token, err = _get_access_token()
    if not token:
        yield f"Ошибка доступа к ГигаЧату: {err}"
        return

    last_user_msg = history[-1]["content"].lower()
    live_context = get_vladivostok_weather() if "погод" in last_user_msg else ""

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
        "max_tokens": 350,
        "temperature": 0.7,
    }

    buffer = ""
    try:
        with session.post(CHAT_URL, headers=headers, json=payload, stream=True, verify=False, timeout=15) as res:
            res.encoding = "utf-8"
            if not res.ok:
                yield f"Ошибка ГигаЧата: код {res.status_code}"
                return

            for raw_line in res.iter_lines(decode_unicode=True):
                if not raw_line or not raw_line.startswith("data: "):
                    continue
                json_str = raw_line[6:].strip()
                if not json_str or json_str == "[DONE]":
                    continue

                try:
                    chunk_data = json.loads(json_str)
                    delta = chunk_data.get("choices", [{}])[0].get("delta", {})
                    if "content" in delta and delta["content"]:
                        buffer += delta["content"]
                except Exception:
                    continue

                # Отдаём готовые предложения на озвучку по мере их появления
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
        yield f"Ошибка связи с ГигаЧатом: {e}"
