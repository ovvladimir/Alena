import math
import random
import threading
import time
import tkinter as tk


class CatOverlay:

    def __init__(self):
        self.running = True
        self.current_volume = 0.0
        self.is_speaking = False
        self.lock = threading.Lock()

        # Настройка главного окна Tkinter
        self.root = tk.Tk()
        self.root.title("Алёна - Аватар")

        # Убираем рамки окна, ставим поверх всех окон
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)

        # Делаем цвет '#010101' полностью прозрачным (работает в Windows)
        self.transparent_color = "#010101"
        self.root.config(bg=self.transparent_color)
        self.root.attributes("-transparentcolor", self.transparent_color)

        # Размеры окна и позиция (правый нижний угол экрана)
        self.width = 240
        self.height = 240
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        pos_x = screen_w - self.width - 30
        pos_y = screen_h - self.height - 60
        self.root.geometry(f"{self.width}x{self.height}+{pos_x}+{pos_y}")

        # Холст для рисования
        self.canvas = tk.Canvas(
            self.root,
            width=self.width,
            height=self.height,
            bg=self.transparent_color,
            highlightthickness=0,
        )
        self.canvas.pack()

        # Позволяем перетаскивать кота мышкой по экрану
        self.canvas.bind("<ButtonPress-1>", self._start_move)
        self.canvas.bind("<B1-Motion>", self._do_move)

        # Состояния анимации (моргание и покачивание)
        self.is_blinking = False
        self.next_blink_time = time.time() + random.uniform(2.0, 5.0)
        self.blink_end_time = 0.0
        self.phase = 0.0  # Фаза для плавного покачивания

    def _start_move(self, event):
        self._drag_x = event.x
        self._drag_y = event.y

    def _do_move(self, event):
        x = self.root.winfo_x() + (event.x - self._drag_x)
        y = self.root.winfo_y() + (event.y - self._drag_y)
        self.root.geometry(f"+{x}+{y}")

    def set_speech_state(self, speaking: bool, volume: float = 0.0):
        """Вызывается из аудиопотока Silero для передачи текущей громкости."""
        with self.lock:
            self.is_speaking = speaking
            self.current_volume = volume

    def _update_animation(self):
        if not self.running:  # <-- Останавливаем планирование новых кадров
            return
        
        now = time.time()

        with self.lock:
            speaking = self.is_speaking
            vol = self.current_volume

        # 1. Логика случайного моргания
        if not self.is_blinking and now >= self.next_blink_time:
            self.is_blinking = True
            self.blink_end_time = now + 0.14  # Длительность моргания 140 мс
        elif self.is_blinking and now >= self.blink_end_time:
            self.is_blinking = False
            self.next_blink_time = now + random.uniform(2.5, 6.0)

        # 2. Логика покачивания головы и тела
        if speaking and vol > 0.015:
            # При разговоре качается быстрее и амплитуднее
            self.phase += 0.28
            offset_x = math.sin(self.phase) * 5.0
            offset_y = abs(math.cos(self.phase)) * -4.0
        else:
            # В покое легкое "дыхание"
            self.phase += 0.06
            offset_x = 0.0
            offset_y = math.sin(self.phase) * 2.0

        self._draw_cat(offset_x, offset_y, speaking, vol)

        # Обновляем кадр каждые 30 мс (~33 FPS)
        if self.running:
            self.root.after(30, self._update_animation)

    def _draw_cat(self, dx: float, dy: float, speaking: bool, vol: float):
        """Отрисовка мультяшного кота (можно заменить на вывод PNG через PhotoImage)."""
        self.canvas.delete("all")
        cx = 120 + dx
        cy = 130 + dy

        fur_color = "#FF9E44"  # Рыжий окрас
        fur_dark = "#D97724"  # Контур / тени
        ear_inner = "#FFB6C1"  # Розовые ушки

        # Левое и правое ухо
        self.canvas.create_polygon(
            cx - 65,
            cy - 30,
            cx - 55,
            cy - 95,
            cx - 15,
            cy - 60,
            fill=fur_color,
            outline=fur_dark,
            width=3,
        )
        self.canvas.create_polygon(
            cx - 55,
            cy - 40,
            cx - 50,
            cy - 80,
            cx - 25,
            cy - 58,
            fill=ear_inner,
        )

        self.canvas.create_polygon(
            cx + 65,
            cy - 30,
            cx + 55,
            cy - 95,
            cx + 15,
            cy - 60,
            fill=fur_color,
            outline=fur_dark,
            width=3,
        )
        self.canvas.create_polygon(
            cx + 55,
            cy - 40,
            cx + 50,
            cy - 80,
            cx + 25,
            cy - 58,
            fill=ear_inner,
        )

        # Голова
        self.canvas.create_oval(
            cx - 70,
            cy - 65,
            cx + 70,
            cy + 65,
            fill=fur_color,
            outline=fur_dark,
            width=3,
        )

        # Полоски на лбу
        self.canvas.create_line(
            cx, cy - 62, cx, cy - 45, fill=fur_dark, width=3, capstyle=tk.ROUND
        )
        self.canvas.create_line(
            cx - 14,
            cy - 58,
            cx - 10,
            cy - 45,
            fill=fur_dark,
            width=3,
            capstyle=tk.ROUND,
        )
        self.canvas.create_line(
            cx + 14,
            cy - 58,
            cx + 10,
            cy - 45,
            fill=fur_dark,
            width=3,
            capstyle=tk.ROUND,
        )

        # Глаза (открытые или моргающие)
        if self.is_blinking:
            self.canvas.create_arc(
                cx - 42,
                cy - 22,
                cx - 14,
                cy - 2,
                start=180,
                extent=180,
                style=tk.ARC,
                width=3,
                outline="#222222",
            )
            self.canvas.create_arc(
                cx + 14,
                cy - 22,
                cx + 42,
                cy - 2,
                start=180,
                extent=180,
                style=tk.ARC,
                width=3,
                outline="#222222",
            )
        else:
            # Белки глаз
            self.canvas.create_oval(
                cx - 42,
                cy - 28,
                cx - 14,
                cy + 2,
                fill="#FFFFFF",
                outline="#222222",
                width=2,
            )
            self.canvas.create_oval(
                cx + 14,
                cy - 28,
                cx + 42,
                cy + 2,
                fill="#FFFFFF",
                outline="#222222",
                width=2,
            )
            # Зелёные радужки и зрачки
            self.canvas.create_oval(
                cx - 34, cy - 22, cx - 20, cy - 4, fill="#4CAF50", outline=""
            )
            self.canvas.create_oval(
                cx + 20, cy - 22, cx + 34, cy - 4, fill="#4CAF50", outline=""
            )
            self.canvas.create_oval(
                cx - 30, cy - 18, cx - 24, cy - 8, fill="#111111"
            )
            self.canvas.create_oval(
                cx + 24, cy - 18, cx + 30, cy - 8, fill="#111111"
            )
            # Блики в глазах
            self.canvas.create_oval(
                cx - 32, cy - 20, cx - 28, cy - 16, fill="#FFFFFF", outline=""
            )
            self.canvas.create_oval(
                cx + 22, cy - 20, cx + 26, cy - 16, fill="#FFFFFF", outline=""
            )

        # Носик
        self.canvas.create_polygon(
            cx - 8,
            cy + 8,
            cx + 8,
            cy + 8,
            cx,
            cy + 16,
            fill="#FF6B81",
            outline="#222222",
            width=1,
        )

        # Усы
        for side in (-1, 1):
            self.canvas.create_line(
                cx + side * 35,
                cy + 12,
                cx + side * 82,
                cy + 5,
                fill="#333333",
                width=2,
            )
            self.canvas.create_line(
                cx + side * 35,
                cy + 18,
                cx + side * 85,
                cy + 18,
                fill="#333333",
                width=2,
            )
            self.canvas.create_line(
                cx + side * 35,
                cy + 24,
                cx + side * 80,
                cy + 31,
                fill="#333333",
                width=2,
            )

        # Рот (реагирует на громкость Silero!)
        if not speaking or vol < 0.015:
            # Закрытый кошачий ротик "w"
            self.canvas.create_arc(
                cx - 14,
                cy + 12,
                cx,
                cy + 24,
                start=180,
                extent=180,
                style=tk.ARC,
                width=2.5,
                outline="#222222",
            )
            self.canvas.create_arc(
                cx,
                cy + 12,
                cx + 14,
                cy + 24,
                start=180,
                extent=180,
                style=tk.ARC,
                width=2.5,
                outline="#222222",
            )
        else:
            # Открытый рот: высота зависит от текущей амплитуды звука (от 6 до 26 пикселей)
            mouth_h = min(26, max(6, int(vol * 240)))
            self.canvas.create_oval(
                cx - 14,
                cy + 16,
                cx + 14,
                cy + 16 + mouth_h,
                fill="#8B0000",
                outline="#222222",
                width=2,
            )
            # Розовый язычок при широком открытии
            if mouth_h > 12:
                self.canvas.create_oval(
                    cx - 8,
                    cy + 16 + mouth_h // 2,
                    cx + 8,
                    cy + 15 + mouth_h,
                    fill="#FF6B81",
                    outline="",
                )

    def start(self):
        """Запускает цикл отрисовки (вызывать в главном потоке)."""
        self._update_animation()
        self.root.mainloop()

    def close(self):
            """Гарантированно останавливает анимацию и закрывает окно Tkinter."""
            self.running = False
            try:
                self.root.after(0, self.root.destroy)
            except Exception:
                pass
