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

from cat_avatar import CatOverlay

from gemini_client import ask_gemini_stream, check_gemini_connection, RED, GREEN, RESET
from gigachat_client import ask_gigachat_stream, check_gigachat_connection

WAKE_PATTERN = re.compile(r"\bал[её]на\b[,\s!?.]*", re.IGNORECASE)
INTERRUPT_PATTERN = re.compile(r"\b(?:стоп|stop|стой|хватит|замолчи|тихо)\b", re.IGNORECASE)
MAX_HISTORY_MESSAGES = 6

avatar = None

"""
# --- ЗАГРУЗКА МОДЕЛЕЙ --- #
print("Загружаю офлайн-распознавание GigaAM (ONNX) и Silero VAD...")
asr_model = onnx_asr.load_model("gigaam-v3-e2e-ctc", quantization="int8")

device = torch.device('cpu')
torch.set_num_threads(2)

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
torch.set_num_threads(2)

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

audio_queue = queue.Queue(maxsize=200)
is_speaking_now = threading.Event()
stop_speaking_flag = threading.Event()
model_lock = threading.Lock()

def audio_callback(indata, frames, time_info, status):
    """Забирает звук с микрофона в реальном времени без переполнения памяти."""
    try:
        audio_queue.put_nowait(indata[:, 0].copy())
    except queue.Full:
        pass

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
    """Фоновый поток: отслеживает команду 'Стоп' во время озвучки."""
    speech_chunks = []
    silence_chunks = 0
    with model_lock:
        vad_model.reset_states()

    min_chunks = int(0.45 * samplerate / 512)
    max_silence = int(0.25 * samplerate / 512)

    while is_speaking_now.is_set() and not stop_speaking_flag.is_set():
        try:
            chunk = audio_queue.get(timeout=0.1)
        except queue.Empty:
            continue

        with model_lock:
            prob = vad_model(torch.from_numpy(chunk), samplerate).item()

        if prob > 0.55:
            speech_chunks.append(chunk)
            silence_chunks = 0
            if len(speech_chunks) >= min_chunks:
                audio_data = np.concatenate(speech_chunks)
                speech_chunks.clear()
                with model_lock:
                    text = asr_model.recognize(audio_data, sample_rate=samplerate)
                if text and INTERRUPT_PATTERN.search(text):
                    print(f"\n[Прервано пользователем]: {text}")
                    stop_speaking_flag.set()
                    break
        else:
            if speech_chunks:
                silence_chunks += 1
                speech_chunks.append(chunk)
                if silence_chunks >= max_silence:
                    speech_chunks.clear()
                    silence_chunks = 0

def speak_stream(sentence_iterable):
    """Принимает строку или генератор предложений, синтезирует с предзагрузкой и озвучивает через единый OutputStream."""
    if isinstance(sentence_iterable, str):
        sentence_iterable = [sentence_iterable]

    was_playing = radio_player.is_playing()
    if was_playing:
        radio_player.audio_set_volume(15)

    stop_speaking_flag.clear()
    is_speaking_now.set()

    # Очищаем старые данные из очереди микрофона
    while True:
        try:
            audio_queue.get_nowait()
        except queue.Empty:
            break

    # Очередь предзагрузки: хранит до 2 готовых аудиофрагментов вперёд
    tts_queue = queue.Queue(maxsize=2)

    def playback_worker():
        """Отдельный поток воспроизведения: не блокирует главный поток и обновляет анимацию кота."""
        try:
            with sd.OutputStream(
                samplerate=48000, channels=1, dtype="float32"
            ) as out_stream:
                while not stop_speaking_flag.is_set():
                    try:
                        audio_np = tts_queue.get(timeout=0.1)
                    except queue.Empty:
                        if avatar:
                            avatar.set_speech_state(False, 0.0)
                        continue

                    # Сигнал завершения очереди
                    if audio_np is None:
                        break

                    # Порции по 1600 сэмплов (~33 мс) для плавной синхронизации губ (30 FPS)
                    chunk_size = 1600
                    for i in range(0, len(audio_np), chunk_size):
                        if stop_speaking_flag.is_set():
                            break
                        piece = audio_np[i : i + chunk_size]

                        # Вычисляем громкость (RMS) кусочка и передаём коту
                        if avatar:
                            rms = float(np.sqrt(np.mean(piece**2)))
                            avatar.set_speech_state(True, rms)

                        out_stream.write(piece)

                    # Пауза между предложениями — закрываем рот
                    if avatar:
                        avatar.set_speech_state(False, 0.0)
        except Exception as e:
            print(f"\n[Ошибка аудиопотока]: {e}")
        finally:
            if avatar:
                avatar.set_speech_state(False, 0.0)

    interrupt_thread = threading.Thread(target=monitor_interruption, daemon=True)
    play_thread = threading.Thread(target=playback_worker, daemon=True)
    interrupt_thread.start()
    play_thread.start()

    full_reply = []
    print("Алёна: ", end="", flush=True)

    try:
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
                # Защищаем вызов PyTorch общим замком, чтобы избежать конфликта потоков с VAD/ASR
                with model_lock:
                    audio = silero_model.apply_tts(
                        text=safe_text,
                        speaker='xenia',
                        sample_rate=48000,
                        put_accent=True,
                        put_yo=True
                    )
                audio_np = audio.numpy().astype(np.float32)
            except Exception as e:
                print(f"\n[Ошибка синтеза]: {e}")
                continue

            # Кладём готовый звук в очередь воспроизведения с таймаутом (не блокируя Ctrl+C)
            while not stop_speaking_flag.is_set():
                try:
                    tts_queue.put(audio_np, timeout=0.1)
                    break
                except queue.Full:
                    continue

        # Сигнализируем потоку воспроизведения, что предложения закончились
        if not stop_speaking_flag.is_set():
            while not stop_speaking_flag.is_set():
                try:
                    tts_queue.put(None, timeout=0.1)
                    break
                except queue.Full:
                    continue

        # Ждём окончания речи (короткие sleep позволяют Python мгновенно поймать Ctrl+C)
        while play_thread.is_alive():
            if stop_speaking_flag.is_set():
                break
            time.sleep(0.05)

    except KeyboardInterrupt:
        stop_speaking_flag.set()
        raise

    finally:  # <-- Вот этот блок в конце speak_stream
        if avatar:
            avatar.set_speech_state(False, 0.0)
        print()
        is_speaking_now.clear()
        stop_speaking_flag.set()
        play_thread.join(timeout=1.0)
        interrupt_thread.join(timeout=1.0)

        time.sleep(0.15)
        while True:
            try:
                audio_queue.get_nowait()
            except queue.Empty:
                break

        if was_playing:
            radio_player.audio_set_volume(radio_state["volume"])

    return " ".join(full_reply).strip()

# --- ОФЛАЙН-СЛУШАТЕЛЬ GIGAAM + SILERO VAD ---
def listen_phrase(samplerate=16000, timeout_sec=None):
    """Ждёт речь по VAD, записывает до паузы (0.75 сек) и распознаёт через GigaAM."""
    MIN_VOICE_RMS = 0.01  # Всё, что ниже MIN_VOICE_RMS программа считает фоном/тишиной и игнорирует (подбирается под микрофон: от 0.01 до 0.03).
    VAD_THRESHOLD = 0.7  # Порог уверенности VAD (вместо 0.5). 0.75 реагирует только на чёткий голос рядом с микрофоном.

    speech_buffer = []
    pre_buffer = []
    is_speaking = False
    silence_chunks = 0

    chunk_duration = 512 / samplerate
    max_silence_chunks = int(0.75 / chunk_duration)  # пауза человека, после которой Алёна начинает отвечать
    max_speech_chunks = int(20.0 / chunk_duration)
    pre_buffer_limit = int(0.25 / chunk_duration)
    start_time = time.time()

    with model_lock:
        vad_model.reset_states()

    while True:
        if timeout_sec and not is_speaking and (time.time() - start_time > timeout_sec):
            return ""

        try:
            chunk = audio_queue.get(timeout=0.1)
        except queue.Empty:
            continue

        # Вычисляем громкость текущего кусочка с микрофона
        rms = float(np.sqrt(np.mean(chunk**2)))
        if rms < MIN_VOICE_RMS and not is_speaking:
            # Считаем тихим фоном: обновляем pre_buffer, но не запускаем запись речи
            pre_buffer.append(chunk)
            if len(pre_buffer) > pre_buffer_limit:
                pre_buffer.pop(0)
            continue

        with model_lock:
            speech_prob = vad_model(torch.from_numpy(chunk), samplerate).item()

        if speech_prob > VAD_THRESHOLD:  # Реагирует только на чёткий голос рядом с микрофоном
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
    with model_lock:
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
    media.release()
    radio_player.audio_set_volume(radio_state["volume"])
    radio_player.play()

def stop_radio():
    radio_player.stop()

def handle_pc_command(cmd):
    """Проверяет локальные команды управления ПК с учётом порядка приоритетов."""

    if any(w in cmd for w in ["включи звук", "верни звук"]):
        # Любое изменение громкости в Windows автоматически снимает состояние Mute
        press_media_key(0xAF, times=1)
        press_media_key(0xAE, times=1)
        return "Звук включён."

    # Остановка радио/музыки
    if any(w in cmd for w in ["стоп", "выключи музыку", "выключи радио", "останови радио", "хватит играть"]):
        stop_radio()
        return "Выключаю."

    # Явное отключение звука (гарантированный Mute без инверсии)
    if any(w in cmd for w in ["выключи звук", "без звука", "отключи звук"]):
        # Нажатие Volume Down снимает Mute, если он был, а последующий Mute гарантированно выключает звук
        press_media_key(0xAE, times=1)
        press_media_key(0xAD, times=1)
        return "Звук выключен."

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
    if any(w in cmd for w in ["пауза", "поставь на паузу", "воспроизведение", "продолжи", "возобнови"]):
        radio_player.pause()
        return "Выполнено."

    if any(w in cmd for w in ["следующий трек", "переключи трек", "следующая песня"]):
        press_media_key(0xB0, times=1)
        return "Переключаю."

    if any(w in cmd for w in ["предыдущий трек", "верни трек", "предыдущая песня"]):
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
        r"^(?:найди в интернете|найди в яндексе|найди в браузере|найди|погугли|загугли|поищи)\s+(?:пожалуйста\s+)?(.+)",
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
    gem_ok = False
    giga_ok = False

    with sd.InputStream(samplerate=samplerate, blocksize=512, dtype="float32", channels=1, callback=audio_callback):
        gem_ok, gem_status = check_gemini_connection()
        if gem_ok:
            print(f"{GREEN}[Нейросеть: Gemini]{RESET}")
            speak_stream("Привет! Алёна слушает.")
        else:
            print(f"Статус: {gem_status}. {GREEN}Переходим на GigaChat.{RESET}")
            giga_ok, giga_status = check_gigachat_connection()
            if giga_ok:
                print(f"{GREEN}[Нейросеть: GigaChat]{RESET}")
                speak_stream("Привет! Алёна слушает.")
            else:
                print(f"Статус: {giga_status}")
                print(f"{RED}[Нейросети не доступны]{RESET}")
                speak_stream("Привет! Внимание: нейросети сейчас недоступны, но команды компьютера работают.")
        
        print("\nОжидаю вопрос или команду («Алёна...»)...")

        while True:
            raw_text = listen_phrase(samplerate)
            if not raw_text:
                continue
            print(f"Услышано: {raw_text}")
            # Если слово "Стоп" / "Stop." прилетело с опозданием — просто игнорируем его
            if INTERRUPT_PATTERN.fullmatch(raw_text.strip(" .!?")):
                continue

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
                speak_stream("Пока пока ...")
                if avatar:
                    avatar.close()
                    time.sleep(0.1)
                os._exit(0)

            # Очистка памяти диалога
            if any(phrase in cmd_lower for phrase in ["новый диалог", "очисти память", "сбрось контекст"]):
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
            if not gem_ok and not giga_ok:
                speak_stream("Извини, нейросети сейчас недоступны. Я могу выполнять только команды компьютера.")
                print("\nОжидаю вопрос или команду («Алёна...»)...")
                continue

            beep_processing()
            
            # Формируем временную историю с новым вопросом, не меняя основную
            temp_history = chat_history + [{"role": "user", "content": command}]

            if gem_ok:
                answer_stream = ask_gemini_stream(temp_history)
            else:
                answer_stream = ask_gigachat_stream(temp_history)
            
            full_answer = speak_stream(answer_stream)

            # Сохраняем в память только если ответ реально был получен
            if full_answer:
                chat_history.append({"role": "user", "content": command})
                chat_history.append({"role": "assistant", "content": full_answer})
                if len(chat_history) > MAX_HISTORY_MESSAGES:
                    chat_history = chat_history[-MAX_HISTORY_MESSAGES:]

            print("\nОжидаю вопрос или команду («Алёна...»)...")

if __name__ == "__main__":
    avatar = CatOverlay()

    # Запускаем голосовой цикл Алёны в фоновом потоке
    assistant_thread = threading.Thread(target=main, daemon=True)
    assistant_thread.start()

    # Запускаем окно кота в главном потоке (требование Windows/Tkinter)
    try:
        avatar.start()
    except KeyboardInterrupt:
        print("\nЗавершение работы...")
