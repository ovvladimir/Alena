# pip install "onnx-asr[cpu,hub]"
# pip install python-vlc (также установить плейер vlc)

# Silero (голосовой пакет) загружается в C:\Users\Lenovo\.cache\torch\hub\snakers4_silero-models_master и C:\Users\Lenovo\.cache\torch\hub\snakers4_silero-vad_master
# GigaAM (onnx-asr) загружается а C:\Users\Lenovo\.cache\huggingface\hub\models--istupakov--gigaam-v3-onnx\snapshots
# Загрузка при первом запуске в указанные выше папки (строки в коде закоментированы), затем модели перемещаются в папку models

' ВАЖНО! Для работы GEMINI необходим VPN (не все WARP в Amnezia VPN подходят)'
# Отключаем сетевые запросы Hugging Face (GigaAM) и скрываем предупреждение PyTorch
import os
import warnings
os.environ["HF_HUB_OFFLINE"] = "1"
warnings.filterwarnings("ignore", category=FutureWarning)

import ctypes
import time
import queue
import re
import subprocess
import threading
import webbrowser
import winsound
import numpy as np
import onnx_asr
import sounddevice as sd
import torch
import vlc
import urllib.parse

from gemini_client import ask_gemini_stream, check_gemini_connection, RED, GREEN, RESET
from gigachat_client import ask_gigachat_stream, check_gigachat_connection

WAKE_PATTERN = re.compile(r"\bал[её]на\b[,\s!?.]*", re.IGNORECASE)
INTERRUPT_PATTERN = re.compile(r"\b(?:стоп|хватит|замолчи|тихо)\b", re.IGNORECASE)
MAX_HISTORY_MESSAGES = 6

"""
# --- ЗАГРУЗКА МОДЕЛЕЙ --- #
print("Загружаю офлайн-распознавание GigaAM (ONNX) и Silero VAD...")
asr_model = onnx_asr.load_model("gigaam-v3-e2e-ctc", quantization="int8")

device = torch.device('cpu')
torch.set_num_threads(4)

vad_model, _ = torch.hub.load(
    repo_or_dir='snakers4/silero-vad',
    model='silero_vad',
    trust_repo=True
)
vad_model.to(device)

print("Загружаю синтезатор речи Silero TTS...")
silero_model, _ = torch.hub.load(
    repo_or_dir='snakers4/silero-models',
    model='silero_tts',
    language='ru',
    speaker='v4_ru',
    trust_repo=True
)
print(f"Silero TTS использует устройство: {device}")
silero_model.to(device)
# --- КОНЕЦ ЗАГРУЗКИ МОДЕЛЕЙ --- #
"""

# --- ПОЛНОСТЬЮ АВТОНОМНАЯ ЗАГРУЗКА МОДЕЛЕЙ --- #
# Определяем папку models рядом со скриптом
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(BASE_DIR, "models")

# Указываем PyTorch искать папку checkpoints внутри нашей папки models
torch.hub.set_dir(MODELS_DIR)

print("Загружаю локальные модели GigaAM и Silero VAD...")
asr_model = onnx_asr.load_model(
    "gigaam-v3-e2e-ctc",
    path=os.path.join(MODELS_DIR, "gigaam"),
    quantization="int8"
)

device = torch.device('cpu')
torch.set_num_threads(4)

vad_model, _ = torch.hub.load(
    repo_or_dir=os.path.join(MODELS_DIR, "snakers4_silero-vad_master"),
    model='silero_vad',
    source='local',
    trust_repo=True
)
vad_model.to(device)

print("Загружаю локальный синтезатор речи Silero TTS...")
silero_model, _ = torch.hub.load(
    repo_or_dir=os.path.join(MODELS_DIR, "snakers4_silero-models_master"),
    model='silero_tts',
    language='ru',
    speaker='v4_ru',
    source='local',
    trust_repo=True
)
silero_model.to(device)
# --- КОНЕЦ ЗАГРУЗКИ МОДЕЛЕЙ --- #

audio_queue = queue.Queue()
is_speaking_now = threading.Event()
stop_speaking_flag = threading.Event()

def audio_callback(indata, frames, time_info, status):
    """Забирает звук с микрофона в реальном времени."""
    audio_queue.put(indata[:, 0].copy())

# --- ЗВУКОВЫЕ СИГНАЛЫ ---
def beep_wake():
    winsound.Beep(700, 70)
    winsound.Beep(1050, 90)

def beep_processing():
    winsound.Beep(550, 70)

# --- ОЗВУЧКА SILERO С ПРЕРЫВАНИЕМ И ПРЕДЗАГРУЗКОЙ ---
def clean_text_for_silero(text):
    text = text.replace("—", ",").replace("–", ",").replace(" - ", ", ")
    text = re.sub(r"[^а-яА-ЯёЁ0-9\s.,!?;:\-\+]", " ", text)
    return re.sub(r"\s+", " ", text).strip()

def monitor_interruption(samplerate=16000):
    """Фоновый поток: отслеживает только команду 'Стоп' во время озвучки."""
    speech_chunks = []
    vad_model.reset_states()
    while is_speaking_now.is_set() and not stop_speaking_flag.is_set():
        try:
            chunk = audio_queue.get(timeout=0.1)
        except queue.Empty:
            continue

        prob = vad_model(torch.from_numpy(chunk), samplerate).item()
        # Повышенный порог отсечения шума (0.75), чтобы отсечь голос самой Алёны и другие голоса из колонок
        if prob > 0.70:
            speech_chunks.append(chunk)
            if len(speech_chunks) >= int(0.5 * samplerate / 512):
                audio_data = np.concatenate(speech_chunks)
                text = asr_model.recognize(audio_data, sample_rate=samplerate)
                if INTERRUPT_PATTERN.search(text):
                    print(f"\n[Прервано пользователем]: {text}")
                    stop_speaking_flag.set()
                    sd.stop()
                    break
                speech_chunks.clear()
        else:
            speech_chunks.clear()

def speak_stream(sentence_iterable):
    """Принимает строку или генератор предложений, озвучивает голосом Silero (xenia) сразу и возвращает полный текст."""
    if isinstance(sentence_iterable, str):
        sentence_iterable = [sentence_iterable]

    was_playing = radio_player.is_playing()
    if was_playing:
        radio_player.audio_set_volume(15)

    stop_speaking_flag.clear()
    is_speaking_now.set()

    while not audio_queue.empty():
        audio_queue.get_nowait()

    interrupt_thread = threading.Thread(target=monitor_interruption, daemon=True)
    interrupt_thread.start()

    tts_queue = queue.Queue(maxsize=3)
    full_reply = []

    def tts_worker():
        # В консоль выводим чистый текст
        print("Алёна: ", end="", flush=True)
        for raw_sentence in sentence_iterable:
            if stop_speaking_flag.is_set():
                break
            clean_print = raw_sentence.replace('+', '')
            print(clean_print, end=" ", flush=True)
            full_reply.append(clean_print)

            safe_text = clean_text_for_silero(raw_sentence)
            if not safe_text or not re.search(r'[а-яА-ЯёЁ0-9]', safe_text):
                continue

            try:
                audio = silero_model.apply_tts(
                    text=safe_text,
                    speaker='xenia',
                    sample_rate=48000,
                    put_accent=True,
                    put_yo=True
                )
                tts_queue.put(audio.numpy())
            except Exception as e:
                print(f"\n[Ошибка синтеза]: {e}")
        print()
        tts_queue.put(None)

    threading.Thread(target=tts_worker, daemon=True).start()

    try:
        while True:
            audio_np = tts_queue.get()
            if audio_np is None or stop_speaking_flag.is_set():
                break
            sd.play(audio_np, 48000)
            while sd.get_stream().active:
                if stop_speaking_flag.is_set():
                    sd.stop()
                    break
                time.sleep(0.05)
    finally:
        is_speaking_now.clear()
        interrupt_thread.join(timeout=0.3)
        time.sleep(0.25)
        while not audio_queue.empty():
            audio_queue.get_nowait()
        if was_playing:
            radio_player.audio_set_volume(radio_state["volume"])

    return " ".join(full_reply).strip()

# --- ОФЛАЙН-СЛУШАТЕЛЬ GIGAAM + SILERO VAD ---
def listen_phrase(samplerate=16000, timeout_sec=None):
    """Ждёт речь по VAD, записывает до паузы (0.45 сек) и распознаёт через GigaAM."""
    speech_buffer = []
    pre_buffer = []
    is_speaking = False
    silence_chunks = 0

    chunk_duration = 512 / samplerate
    max_silence_chunks = int(0.75 / chunk_duration)  # пауза человека, после которой Алёнв нвчинает отвечать
    max_speech_chunks = int(20.0 / chunk_duration)
    pre_buffer_limit = int(0.25 / chunk_duration)
    start_time = time.time()

    vad_model.reset_states()

    while True:
        if timeout_sec and not is_speaking and (time.time() - start_time > timeout_sec):
            return ""

        try:
            chunk = audio_queue.get(timeout=0.1)
        except queue.Empty:
            continue

        speech_prob = vad_model(torch.from_numpy(chunk), samplerate).item()

        if speech_prob > 0.5:
            if not is_speaking:
                is_speaking = True
                speech_buffer.extend(pre_buffer)
                pre_buffer.clear()
            speech_buffer.append(chunk)
            silence_chunks = 0

            if len(speech_buffer) >= max_speech_chunks:
                break
        else:
            if is_speaking:
                speech_buffer.append(chunk)
                silence_chunks += 1
                if silence_chunks >= max_silence_chunks:
                    break
            else:
                pre_buffer.append(chunk)
                if len(pre_buffer) > pre_buffer_limit:
                    pre_buffer.pop(0)

    if not speech_buffer:
        return ""

    audio_data = np.concatenate(speech_buffer)
    text = asr_model.recognize(audio_data, sample_rate=samplerate)
    return text.strip()

# --- УПРАВЛЕНИЕ КОМПЬЮТЕРОМ WINDOWS ---
def press_media_key(vk_code, times=1):
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk_code, 0, 2, 0)

STREAMS = {
    "nashe": "https://nashe1.hostingradio.ru/nashe-128.mp3",
    "record_main": "https://radiorecord.hostingradio.ru/rr_main96.aacp",
    "record_rock": "https://radiorecord.hostingradio.ru/rock96.aacp",
}

vlc_instance = vlc.Instance("--no-video", "--quiet")
radio_player = vlc_instance.media_player_new()
radio_state = {"volume": 80}

def play_radio(stream_url):
    radio_player.stop()
    media = vlc_instance.media_new(stream_url)
    radio_player.set_media(media)
    radio_player.audio_set_volume(radio_state["volume"])
    radio_player.play()

def stop_radio():
    radio_player.stop()

def handle_pc_command(cmd):
    """Проверяет локальные команды управления ПК с учётом порядка приоритетов."""
    # Явное отключение звука (гарантированный Mute без инверсии)
    if any(w in cmd for w in ["выключи звук", "без звука", "отключи звук"]):
        # Нажатие Volume Down снимает Mute, если он был, а последующий Mute гарантированно выключает звук
        press_media_key(0xAE, times=1)
        press_media_key(0xAD, times=1)
        return "Звук выключен."

    if any(w in cmd for w in ["включи звук", "верни звук"]):
        # Любое изменение громкости в Windows автоматически снимает состояние Mute
        press_media_key(0xAF, times=1)
        press_media_key(0xAE, times=1)
        return "Звук включён."

    # Остановка радио/музыки
    if any(w in cmd for w in ["стоп", "выключи музыку", "выключи радио", "останови радио", "хватит играть"]):
        stop_radio()
        return "Выключаю."

    # Запуск Radio Record
    if "радио" in cmd or "рекорд" in cmd:
        if "рок" in cmd or "rock" in cmd:
            play_radio(STREAMS["record_rock"])
            return "Включаю Рок на Радио Рекорд."
        play_radio(STREAMS["record_main"])
        return "Включаю Радио Рекорд."

    # Запуск Нашего Радио
    if any(w in cmd for w in ["включи музыку", "поставь музыку", "запусти музыку", "наше радио"]):
        play_radio(STREAMS["nashe"])
        return "Включаю Наше Радио."

    # Пауза / продолжение
    if any(w in cmd for w in ["пауза", "поставь на паузу", "воспроизведение", "продолжи", "возобнови", "играй дальше"]):
        radio_player.pause()
        return "Выполнено."

    if any(w in cmd for w in ["следующий трек", "дальше", "переключи трек", "следующая песня"]):
        press_media_key(0xB0, times=1)
        return "Переключаю."

    if any(w in cmd for w in ["предыдущий трек", "назад", "верни трек", "предыдущая песня"]):
        press_media_key(0xB1, times=1)
        return "Возвращаю."

    # Громкость
    if any(w in cmd for w in ["погромче", "прибавь звук", "увеличь громкость", "прибавь громкость"]):
        if radio_player.is_playing():
            radio_state["volume"] = min(100, radio_state["volume"] + 15)
            radio_player.audio_set_volume(radio_state["volume"])
        else:
            press_media_key(0xAF, times=5)
        return "Сделала погромче."

    if any(w in cmd for w in ["потише", "убавь звук", "уменьши громкость", "убавь громкость"]):
        if radio_player.is_playing():
            radio_state["volume"] = max(10, radio_state["volume"] - 15)
            radio_player.audio_set_volume(radio_state["volume"])
        else:
            press_media_key(0xAE, times=5)
        return "Сделала потише."

    # Программы и сайты
    # Калькулятор (в современных Windows 10/11 процесс называется CalculatorApp.exe)
    if "калькулятор" in cmd:
        if any(w in cmd for w in ["закрой", "выключи", "убери"]):
            subprocess.run(["taskkill", "/f", "/im", "CalculatorApp.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "Закрываю калькулятор."
        subprocess.Popen("calc.exe")
        return "Запускаю калькулятор."

    # Блокнот
    if "блокнот" in cmd:
        if any(w in cmd for w in ["закрой", "выключи", "убери"]):
            subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "Закрываю блокнот."
        subprocess.Popen("notepad.exe")
        return "Открываю блокнот."

    # Поиск в браузере (Яндекс)
    search_match = re.match(
        r"^(?:найди в интернете|найди в яндексе|найди в браузере|найди|погугли|загугли|поищи)\s+(.+)",
        cmd
    )
    if search_match:
        query = search_match.group(1).strip()
        params = urllib.parse.urlencode({"text": query})
        base_url = "https://ya.ru" + "/search/?"
        webbrowser.open(base_url + params)
        return f"Ищу: {query}."

    # Браузер и Ютуб
    if "браузер" in cmd or "открой интернет" in cmd or "ютуб" in cmd or "youtube" in cmd:
        if any(w in cmd for w in ["закрой", "выключи", "убери"]):
            # Закрывает основные популярные браузеры
            for proc in ["chrome.exe", "msedge.exe", "browser.exe", "firefox.exe"]:
                subprocess.run(["taskkill", "/f", "/im", proc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "Закрываю браузер."
        if "ютуб" in cmd or "youtube" in cmd:
            webbrowser.open("https://youtube.com")
            return "Открываю Ютуб."
        webbrowser.open("https://ya.ru")
        return "Открываю браузер."

    # Питание компьютера
    if "выключи компьютер" in cmd or "заверши работу" in cmd:
        subprocess.run(["shutdown", "/s", "/t", "10"])
        return "Выключаю компьютер через десять секунд. Для отмены скажите: отмени выключение."

    if "отмени выключение" in cmd or "отмена выключения" in cmd:
        subprocess.run(["shutdown", "/a"])
        return "Выключение компьютера отменено."

    if "спящий режим" in cmd or "переведи в сон" in cmd:
        stop_radio()
        speak_stream("Перевожу компьютер в спящий режим.")
        subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        return ""
    
    return None

# --- ОСНОВНОЙ ЦИКЛ ---
def main():
    samplerate = 16000
    chat_history = []

    with sd.InputStream(samplerate=samplerate, blocksize=512, dtype="float32", channels=1, callback=audio_callback):
        gem_ok, gem_status = check_gemini_connection()
        gig_ok, gig_status = check_gigachat_connection()
        if gem_ok:
            speak_stream("Привет! Алёна слушает.")
            print(f"{GREEN}[Нейросеть: Gemini]{RESET}")
        elif gig_ok:
            speak_stream("Привет! Алёна слушает.")
            print(f"{GREEN}[Нейросеть: GigaChat]{RESET}")
        else:
            speak_stream("Привет! Внимание: нейросети сейчас недоступны, но команды компьютера работают.")
            print(f"{RED}[Нейросети не доступны]{RESET}")
            print(f"Статус: {gem_status}")
            print(f"Статус: {gig_status}")
        
        print("\nОжидаю вопрос или команду («Алёна...»)...")

        while True:
            raw_text = listen_phrase(samplerate)
            if not raw_text:
                continue
            print(f"Услышано: {raw_text}")

            match = WAKE_PATTERN.search(raw_text)
            if not match:
                continue

            beep_wake()
            # Берём только ту часть фразы, которая прозвучала ПОСЛЕ слова «Алёна»
            command = raw_text[match.end():].strip()

            # Если сказали только "Алёна" и замолчали — ждём саму команду
            if not command:
                print("Слушаю ...")
                # Ограничиваем ожидание команды 7 секундами, чтобы не висеть вечно
                command = listen_phrase(samplerate, timeout_sec=7.0)
                command = WAKE_PATTERN.sub("", command).strip()
                print(f"Команда: {command}")

            if not command:
                print("\nОжидаю вопрос или команду («Алёна...»)...")
                continue

            cmd_lower = command.lower().rstrip(".,!?")

            # Выход из программы
            if any(word in cmd_lower for word in ["выход", "отключись"]):
                stop_radio()
                speak_stream(f"{RED}Пока пока ...{RESET}")
                break

            # Очистка памяти диалога
            if any(phrase in cmd_lower for phrase in ["забудь", "новый диалог", "очисти память", "сбрось контекст"]):
                chat_history.clear()
                speak_stream("Память диалога очищена. О чём поговорим?")
                print("\nОжидаю вопрос или команду («Алёна...»)...")
                continue

            # Локальные команды управления ПК
            pc_reply = handle_pc_command(cmd_lower)
            if pc_reply is not None:
                if pc_reply:
                    speak_stream(pc_reply)
                print("\nОжидаю вопрос или команду («Алёна...»)...")
                continue

            # Отправляем вопрос в нейросеть
            beep_processing()
            chat_history.append({"role": "user", "content": command})
            if len(chat_history) > MAX_HISTORY_MESSAGES:
                chat_history = chat_history[-MAX_HISTORY_MESSAGES:]

            if gem_ok:
                answer_stream = ask_gemini_stream(chat_history)
            else:
                answer_stream = ask_gigachat_stream(chat_history)
            
            full_answer = speak_stream(answer_stream)

            if full_answer:
                chat_history.append({"role": "assistant", "content": full_answer})
            if len(chat_history) > MAX_HISTORY_MESSAGES:
                chat_history = chat_history[-MAX_HISTORY_MESSAGES:]

            print("\nОжидаю вопрос или команду («Алёна...»)...")

if __name__ == "__main__":
    main()
    