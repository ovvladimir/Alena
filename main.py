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
import webbrowser
import winsound
import numpy as np
import onnx_asr
import sounddevice as sd
import torch
import vlc

from gemini_client import ask_gemini, check_gemini_connection


WAKE_PATTERN = re.compile(r"^(?:(?:эй|ей|слушай)[,\s]+)?ал[её]на[,\s!?.]*", re.IGNORECASE)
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

def audio_callback(indata, frames, time_info, status):
    """Забирает звук с микрофона в реальном времени (float32)."""
    audio_queue.put(indata[:, 0].copy())

# --- ЗВУКОВЫЕ СИГНАЛЫ ---
def beep_wake():
    """Приятный двойной сигнал вверх: Алёна услышала имя."""
    winsound.Beep(700, 90)
    winsound.Beep(1050, 120)

def beep_processing():
    """Короткий низкий сигнал: запрос отправлен в нейросеть."""
    winsound.Beep(550, 100)

# --- ОЗВУЧКА SILERO ---
def clean_text_for_silero(text):
    text = text.replace("—", ",").replace("–", ",").replace(" - ", ", ")
    text = re.sub(r"[^а-яА-ЯёЁ0-9\s.,!?;:\-\+]", " ", text)
    return re.sub(r"\s+", " ", text).strip()

def speak(text):
    """Озвучивает текст голосом Silero (xenia) и очищает буфер микрофона от эха."""
    if not text:
        return
    # В консоль выводим чистый текст без плюсов
    print(f"Алёна: {text.replace('+', '')}")
    
    safe_text = clean_text_for_silero(text)
    if not safe_text:
        return

    was_playing = radio_player.is_playing()
    if was_playing:
        radio_player.audio_set_volume(15)

    # Разбиваем текст на предложения, чтобы Silero не обрывал длинные ответы
    sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', safe_text) if s.strip()]

    try:
        for sentence in sentences:
            # Пропускаем обрывки, в которых нет ни одной буквы или цифры
            if not re.search(r'[а-яА-ЯёЁ0-9]', sentence):
                continue
            audio = silero_model.apply_tts(
                text=sentence,
                speaker='xenia',
                sample_rate=48000,
                put_accent=True,
                put_yo=True
            )
            sd.play(audio.numpy(), 48000)
            sd.wait()

        time.sleep(0.35)
        while not audio_queue.empty():
            audio_queue.get_nowait()
    except Exception as e:
        print(f"[Ошибка синтеза речи]: {e}")
    finally:
        if was_playing:
            radio_player.audio_set_volume(radio_state["volume"])

# --- ОФЛАЙН-СЛУШАТЕЛЬ GIGAAM + SILERO VAD ---
def listen_phrase(samplerate=16000):
    """Ждёт речь по VAD, записывает до паузы и распознаёт через GigaAM."""
    speech_buffer = []
    pre_buffer = []
    is_speaking = False
    silence_chunks = 0

    chunk_duration = 512 / samplerate
    max_silence_chunks = int(0.75 / chunk_duration)
    max_speech_chunks = int(25.0 / chunk_duration)
    pre_buffer_limit = int(0.3 / chunk_duration)

    vad_model.reset_states()

    while True:
        chunk = audio_queue.get()
        tensor_chunk = torch.from_numpy(chunk)
        speech_prob = vad_model(tensor_chunk, samplerate).item()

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

    audio_data = np.concatenate(speech_buffer)
    text = asr_model.recognize(audio_data, sample_rate=samplerate)
    return text.strip()

# --- УПРАВЛЕНИЕ КОМПЬЮТЕРОМ WINDOWS ---
def press_media_key(vk_code, times=1):
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk_code, 0, 2, 0)

STREAMS = {
    "nashe": "".join(["https://", "nashe1.hostingradio", ".ru:80/nashe-128.mp3"]),
    "record_main": "".join(["https://", "radiorecord.hostingradio", ".ru/rr_main96.aacp"]),
    "record_rock": "".join(["https://", "radiorecord.hostingradio", ".ru/rock96.aacp"]),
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
    """Проверяет, является ли фраза локальной командой управления ПК."""
    # Остановка фоновой музыки или радио (закрывает только скрытый браузер Playwright)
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

    # Мгновенная пауза / продолжение через VLC
    if any(w in cmd for w in ["пауза", "поставь на паузу", "воспроизведение", "продолжи", "возобнови", "играй дальше"]):
        radio_player.pause()
        return "Выполнено."

    if any(w in cmd for w in ["следующий трек", "дальше", "переключи трек", "следующая песня"]):
        press_media_key(0xB0, times=1)
        return "Переключаю."

    if any(w in cmd for w in ["предыдущий трек", "назад", "верни трек", "предыдущая песня"]):
        press_media_key(0xB1, times=1)
        return "Возвращаю."

    # Громкость (отдельно для радио VLC и для системы)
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

    if any(w in cmd for w in ["выключи звук", "без звука", "включи звук"]):
        press_media_key(0xAD, times=1)
        return "Переключила режим звука."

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
        speak("Перевожу компьютер в спящий режим.")
        subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        return ""

    return None

# --- ОСНОВНОЙ ЦИКЛ ---
def main():
    samplerate = 16000
    chat_history = []

    with sd.InputStream(samplerate=samplerate, blocksize=512, dtype="float32", channels=1, callback=audio_callback):
        is_ok, status_msg = check_gemini_connection()
        print(f"Проверка нейросети: {status_msg}")
        if is_ok:
            speak("Привет! Алёна слушает.")
            print("\nОжидаю вопрос или команду («Алёна...»)...")
        else:
            speak("Привет! Внимание: нейросеть сейчас недоступна, но команды компьютера работают.")
            print("\nОжидаю команду («Алёна...»)...")

        while True:
            raw_text = listen_phrase(samplerate)
            if not raw_text:
                continue
            print(f"Услышано: {raw_text}")

            match = WAKE_PATTERN.match(raw_text)
            if not match:
                continue

            beep_wake()
            command = raw_text[match.end():].strip()

            # Если сказали только "Алёна" и замолчали — ждём саму команду
            if not command:
                print("Слушаю команду...")
                command = listen_phrase(samplerate)
                # Если снова начали фразу с "Алёна...", отрезаем имя
                command = WAKE_PATTERN.sub("", command).strip()
                print(f"Команда: {command}")

            if not command:
                print("\nОжидаю команду («Алёна...»)...")
                continue

            cmd_lower = command.lower().rstrip(".,!?")

            # Выход из программы
            if any(word in cmd_lower for word in ["выход", "отключись"]):
                stop_radio()
                speak("Пока пока ...")
                break

            # Очистка памяти диалога
            if any(phrase in cmd_lower for phrase in ["забудь", "новый диалог", "очисти память", "сбрось контекст"]):
                chat_history.clear()
                speak("Память диалога очищена. О чём поговорим?")
                print("\nОжидаю команду («Алёна...»)...")
                continue

            # Локальные команды управления ПК
            pc_reply = handle_pc_command(cmd_lower)
            if pc_reply is not None:
                if pc_reply:
                    speak(pc_reply)
                print("\nОжидаю команду («Алёна...»)...")
                continue

            # Отправляем вопрос в нейросеть (Gemini на Vercel)
            beep_processing()
            chat_history.append({"role": "user", "content": command})
            if len(chat_history) > MAX_HISTORY_MESSAGES:
                chat_history = chat_history[-MAX_HISTORY_MESSAGES:]
            
            answer = ask_gemini(chat_history)
            speak(answer)
            
            chat_history.append({"role": "assistant", "content": answer})
            if len(chat_history) > MAX_HISTORY_MESSAGES:
                chat_history = chat_history[-MAX_HISTORY_MESSAGES:]
            
            print("\nОжидаю команду («Алёна...»)...")

if __name__ == "__main__":
    main()
