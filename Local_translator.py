import os

# Экономичный режим ctranslate2: меньше памяти при загрузке модели.
# Должно стоять до первого импорта argostranslate (настройки читаются при импорте).
# Если захочется максимального качества, можно задать ARGOS_COMPUTE_TYPE=float32,
# но тогда потребуется заметно больше оперативной памяти.
os.environ.setdefault("ARGOS_COMPUTE_TYPE", "int8")
os.environ.setdefault("ARGOS_INTRA_THREADS", "2")
os.environ.setdefault("ARGOS_INTER_THREADS", "1")
os.environ.setdefault("ARGOS_CHUNK_TYPE", "MINISBD")

import tkinter as tk
from tkinter import ttk, messagebox
import threading
import re
import argostranslate.package
import argostranslate.translate
from langdetect import detect, DetectorFactory

DetectorFactory.seed = 0


class TranslatorApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Local translator — Офлайн-переводчик")
        self.root.geometry("550x500")
        self.root.configure(padx=15, pady=15)

        self.langs_map = {}      # "Russian (ru)" -> "ru"
        self.code_to_name = {}   # "ru" -> "Russian (ru)"
        self.detect_timer = None
        self.translate_timer = None
        self.last_request_id = 0

        self.setup_ui()
        self.setup_clipboard_support()
        self.refresh_installed_languages()

    def setup_ui(self):
        # Верхняя панель языков
        top_frame = ttk.Frame(self.root)
        top_frame.pack(fill="x", pady=(0, 8))

        self.from_var = tk.StringVar()
        self.from_combo = ttk.Combobox(top_frame, textvariable=self.from_var, state="readonly", width=17)
        self.from_combo.pack(side="left")
        self.from_combo.bind("<<ComboboxSelected>>", lambda e: self.schedule_live_translation(100))

        btn_swap = ttk.Button(top_frame, text="⇄", width=3, command=self.swap_languages)
        btn_swap.pack(side="left", padx=5)

        self.to_var = tk.StringVar()
        self.to_combo = ttk.Combobox(top_frame, textvariable=self.to_var, state="readonly", width=17)
        self.to_combo.pack(side="left")
        self.to_combo.bind("<<ComboboxSelected>>", lambda e: self.schedule_live_translation(100))

        btn_manage = ttk.Button(top_frame, text="+ Языки", command=self.open_package_manager)
        btn_manage.pack(side="right")

        # Панель настроек (чекбоксы в одну строку)
        opts_frame = ttk.Frame(self.root)
        opts_frame.pack(fill="x", pady=(0, 8))

        self.auto_lang_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            opts_frame,
            text="Автоязык при вводе",
            variable=self.auto_lang_var
        ).pack(side="left")

        self.live_trans_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            opts_frame,
            text="Переводить на лету",
            variable=self.live_trans_var
        ).pack(side="left", padx=(15, 0))

        # Заголовок и кнопки для поля ввода
        in_header = ttk.Frame(self.root)
        in_header.pack(fill="x")
        tk.Label(in_header, text="Исходный текст:", font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Button(in_header, text="Очистить", width=9, command=self.clear_all).pack(side="right", padx=(5, 0))
        ttk.Button(in_header, text="Вставить", width=9, command=self.paste_to_input).pack(side="right")

        self.input_box = tk.Text(self.root, height=7, font=("Segoe UI", 11), wrap="word", undo=True)
        self.input_box.pack(fill="both", expand=True, pady=(4, 10))
        self.input_box.bind("<KeyRelease>", self.on_text_change)

        # Кнопка ручного перевода и индикатор статуса
        action_frame = ttk.Frame(self.root)
        action_frame.pack(fill="x", pady=4)

        self.btn_translate = ttk.Button(action_frame, text="Перевести (Ctrl + Enter)", command=self.start_translation)
        self.btn_translate.pack(side="left", ipadx=10, ipady=3)

        self.status_lbl = tk.Label(action_frame, text="Готов к работе", font=("Segoe UI", 9), fg="#666666")
        self.status_lbl.pack(side="right")

        # Заголовок и кнопка копирования для поля вывода
        out_header = ttk.Frame(self.root)
        out_header.pack(fill="x", pady=(6, 0))
        tk.Label(out_header, text="Перевод:", font=("Segoe UI", 10, "bold")).pack(side="left")
        self.btn_copy = ttk.Button(out_header, text="Копировать", width=12, command=self.copy_output)
        self.btn_copy.pack(side="right")

        self.output_box = tk.Text(self.root, height=7, font=("Segoe UI", 11), wrap="word", state="disabled", bg="#f4f4f4")
        self.output_box.pack(fill="both", expand=True, pady=(4, 0))

        self.root.bind("<Control-Return>", lambda e: self.start_translation())

    # --- Поддержка мыши и горячих клавиш на любой раскладке ---
    def setup_clipboard_support(self):
        self.in_menu = tk.Menu(self.root, tearoff=0)
        self.in_menu.add_command(label="Вырезать", command=lambda: self.input_box.event_generate("<<Cut>>"))
        self.in_menu.add_command(label="Копировать", command=lambda: self.input_box.event_generate("<<Copy>>"))
        self.in_menu.add_command(label="Вставить", command=self.paste_to_input)
        self.in_menu.add_separator()
        self.in_menu.add_command(label="Выделить всё", command=lambda: self.select_all(self.input_box))
        self.in_menu.add_command(label="Очистить всё", command=self.clear_all)

        self.out_menu = tk.Menu(self.root, tearoff=0)
        self.out_menu.add_command(label="Копировать выделенное", command=lambda: self.output_box.event_generate("<<Copy>>"))
        self.out_menu.add_command(label="Копировать весь перевод", command=self.copy_output)
        self.out_menu.add_separator()
        self.out_menu.add_command(label="Выделить всё", command=lambda: self.select_all(self.output_box))

        self.input_box.bind("<Button-3>", lambda e: self.show_menu(e, self.in_menu))
        self.output_box.bind("<Button-3>", lambda e: self.show_menu(e, self.out_menu))

        self.root.bind_all("<Control-KeyPress>", self.fix_russian_hotkeys)

    def fix_russian_hotkeys(self, event):
        ctrl = (event.state & 0x4) != 0
        if not ctrl:
            return
        widget = self.root.focus_get()
        if not isinstance(widget, tk.Text):
            return

        if event.keycode == 67:    # C
            widget.event_generate("<<Copy>>")
            return "break"
        elif event.keycode == 86 and widget == self.input_box:  # V
            self.paste_to_input()
            return "break"
        elif event.keycode == 88 and widget == self.input_box:  # X
            widget.event_generate("<<Cut>>")
            self.on_text_change()
            return "break"
        elif event.keycode == 65:  # A
            self.select_all(widget)
            return "break"

    def show_menu(self, event, menu):
        menu.tk_popup(event.x_root, event.y_root)

    def select_all(self, widget):
        widget.tag_add("sel", "1.0", "end-1c")
        widget.mark_set("insert", "1.0")
        widget.see("insert")

    def clear_all(self):
        self.last_request_id += 1
        self.input_box.delete("1.0", tk.END)
        self.update_output("", request_id=self.last_request_id)
        self.status_lbl.config(text="Очищено")

    def paste_to_input(self):
        try:
            clip = self.root.clipboard_get()
            if self.input_box.tag_ranges("sel"):
                self.input_box.delete("sel.first", "sel.last")
            self.input_box.insert(tk.INSERT, clip)
            self.on_text_change()
        except tk.TclError:
            pass

    def copy_output(self):
        text = self.output_box.get("1.0", tk.END).strip()
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.btn_copy.config(text="Скопировано!")
            self.root.after(1200, lambda: self.btn_copy.config(text="Копировать"))

    # --- Живое автоопределение языка и автоперевод ---
    def on_text_change(self, event=None):
        text = self.input_box.get("1.0", tk.END).strip()
        if not text:
            self.last_request_id += 1
            self.update_output("", request_id=self.last_request_id)
            self.status_lbl.config(text="Готов к работе")
            return

        if self.auto_lang_var.get():
            if self.detect_timer:
                self.root.after_cancel(self.detect_timer)
            self.detect_timer = self.root.after(120, self.detect_and_update_combos)

        if self.live_trans_var.get():
            self.schedule_live_translation(450)

    def schedule_live_translation(self, delay_ms=450):
        if self.translate_timer:
            self.root.after_cancel(self.translate_timer)
        self.translate_timer = self.root.after(delay_ms, lambda: self.start_translation(is_live=True))

    def detect_and_update_combos(self):
        text = self.input_box.get("1.0", tk.END).strip()
        if not text or not self.code_to_name:
            return

        detected_code = None

        if len(text) < 12:
            if re.search(r"[а-яА-ЯёЁ]", text):
                detected_code = "ru"
            elif re.search(r"[a-zA-Z]", text):
                curr_code = self.langs_map.get(self.from_var.get(), "")
                detected_code = curr_code if curr_code in ("en", "de", "fr", "es", "it", "pt", "pl") else "en"
        else:
            try:
                detected_code = detect(text)
            except Exception:
                pass

        if detected_code and detected_code in self.code_to_name:
            detected_name = self.code_to_name[detected_code]
            current_from = self.from_var.get()
            current_to = self.to_var.get()

            if detected_name == current_to:
                self.from_var.set(detected_name)
                self.to_var.set(current_from)
            elif detected_name != current_from:
                self.from_var.set(detected_name)
                if detected_code != "ru" and "ru" in self.code_to_name:
                    self.to_var.set(self.code_to_name["ru"])

    # --- Управление языками и перевод ---
    def refresh_installed_languages(self):
        installed = argostranslate.translate.get_installed_languages()
        self.langs_map = {f"{lang.name} ({lang.code})": lang.code for lang in installed}
        self.code_to_name = {lang.code: f"{lang.name} ({lang.code})" for lang in installed}
        names = sorted(list(self.langs_map.keys()))

        self.from_combo["values"] = names
        self.to_combo["values"] = names

        if names:
            if not self.from_var.get() or self.from_var.get() not in names:
                self.from_var.set(self.code_to_name.get("en", names[0]))
            if not self.to_var.get() or self.to_var.get() not in names:
                self.to_var.set(self.code_to_name.get("ru", names[-1]))

    def swap_languages(self):
        f, t = self.from_var.get(), self.to_var.get()
        self.from_var.set(t)
        self.to_var.set(f)
        # Если в поле вывода уже есть текст, переносим его наверх для обратного перевода
        out_text = self.output_box.get("1.0", tk.END).strip()
        if out_text and not out_text.startswith("Ошибка перевода:"):
            self.input_box.delete("1.0", tk.END)
            self.input_box.insert("1.0", out_text)
        self.schedule_live_translation(100)

    def start_translation(self, is_live=False):
        text = self.input_box.get("1.0", tk.END).strip()
        if not text:
            return

        if not self.langs_map:
            if not is_live:
                messagebox.showwarning("Нет языков", "Сначала установите языковые пакеты через кнопку «+ Языки».")
            return

        if self.auto_lang_var.get():
            self.detect_and_update_combos()

        from_code = self.langs_map.get(self.from_var.get())
        to_code = self.langs_map.get(self.to_var.get())
        if not from_code or not to_code:
            return

        self.last_request_id += 1
        req_id = self.last_request_id

        self.status_lbl.config(text="Перевожу...")
        if not is_live:
            self.btn_translate.config(state="disabled")

        def worker():
            try:
                result = argostranslate.translate.translate(text, from_code, to_code)
            except Exception as e:
                msg = str(e) or type(e).__name__
                if isinstance(e, MemoryError) or "bad allocation" in msg:
                    hint = "(Не хватает памяти: закройте лишние программы/вкладки или увеличьте файл подкачки)"
                elif from_code == to_code:
                    hint = "(Выбран один и тот же язык — выберите другой язык перевода)"
                else:
                    hint = "(Возможно, не установлен пакет для этой пары языков)"
                result = f"Ошибка перевода: {msg}\n{hint}"
            self.root.after(0, lambda: self.update_output(result, req_id))

        threading.Thread(target=worker, daemon=True).start()

    def update_output(self, result, request_id):
        # Игнорируем устаревшие ответы, если пользователь уже успел допечатать текст
        if request_id != self.last_request_id:
            return

        self.output_box.config(state="normal")
        self.output_box.delete("1.0", tk.END)
        self.output_box.insert("1.0", result)
        self.output_box.config(state="disabled")
        self.btn_translate.config(state="normal")
        self.status_lbl.config(text="Готово" if result else "Готов к работе")

    # --- Менеджер загрузки языков ---
    def open_package_manager(self):
        win = tk.Toplevel(self.root)
        win.title("Загрузка языковых пакетов")
        win.geometry("420x380")
        win.configure(padx=15, pady=15)
        win.transient(self.root)
        win.grab_set()

        status_lbl = tk.Label(win, text="Загружаю список доступных языков из сети...", font=("Segoe UI", 9))
        status_lbl.pack(anchor="w", pady=(0, 8))

        list_frame = ttk.Frame(win)
        list_frame.pack(fill="both", expand=True)

        scrollbar = ttk.Scrollbar(list_frame)
        scrollbar.pack(side="right", fill="y")

        listbox = tk.Listbox(list_frame, yscrollcommand=scrollbar.set, font=("Segoe UI", 10))
        listbox.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=listbox.yview)

        btn_install = ttk.Button(win, text="Скачать и установить выбранный", state="disabled")
        btn_install.pack(pady=(10, 0), fill="x")

        packages_list = []

        def load_index():
            try:
                argostranslate.package.update_package_index()
                avail = argostranslate.package.get_available_packages()
                installed_pairs = {
                    (p.from_code, p.to_code) for p in argostranslate.package.get_installed_packages()
                }

                def populate():
                    if not win.winfo_exists():
                        return
                    packages_list.extend(avail)
                    for pkg in avail:
                        mark = " [Установлен]" if (pkg.from_code, pkg.to_code) in installed_pairs else ""
                        listbox.insert(tk.END, f"{pkg.from_name} → {pkg.to_name}{mark}")
                    status_lbl.config(text="Выберите языковую пару для установки:")
                    btn_install.config(state="normal")

                self.root.after(0, populate)
            except Exception as e:
                def on_net_err():
                    if win.winfo_exists():
                        status_lbl.config(text=f"Ошибка сети: {e}")
                self.root.after(0, on_net_err)

        def install_selected():
            sel = listbox.curselection()
            if not sel:
                return
            idx = sel[0]
            pkg = packages_list[idx]

            btn_install.config(state="disabled", text="Скачиваю (~100 МБ), подождите...")
            status_lbl.config(text=f"Установка {pkg.from_name} → {pkg.to_name}...")

            def do_install():
                try:
                    argostranslate.package.install_from_path(pkg.download())
                    def on_done():
                        self.refresh_installed_languages()
                        if win.winfo_exists():
                            listbox.delete(idx)
                            listbox.insert(idx, f"{pkg.from_name} → {pkg.to_name} [Установлен]")
                            status_lbl.config(text=f"Готово! Пакет {pkg.from_name} → {pkg.to_name} установлен.")
                            btn_install.config(state="normal", text="Скачать и установить выбранный")
                    self.root.after(0, on_done)
                except Exception as e:
                    def on_err():
                        if win.winfo_exists():
                            status_lbl.config(text=f"Ошибка установки: {e}")
                            btn_install.config(state="normal", text="Скачать и установить выбранный")
                    self.root.after(0, on_err)

            threading.Thread(target=do_install, daemon=True).start()

        btn_install.config(command=install_selected)
        threading.Thread(target=load_index, daemon=True).start()


if __name__ == "__main__":
    root = tk.Tk()
    app = TranslatorApp(root)
    root.mainloop()
