#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Kindle2PDFの初心者向けGUI。"""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from kindle2pdf import Kindle2PDF, default_output_dir, ensure_pdf_suffix


class Kindle2PDFApp:
    """撮影設定、進捗表示、停止操作を提供するTkinterアプリ。"""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Kindle2PDF")
        self.root.geometry("760x650")
        self.root.minsize(680, 570)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.closing = False
        self.worker: Optional[threading.Thread] = None
        self.stop_event: Optional[threading.Event] = None
        self.converter: Optional[Kindle2PDF] = None
        self.pending_resolver: Optional[Callable[[object], None]] = None

        self.pages_var = tk.StringVar(value="200")
        self.output_var = tk.StringVar(value=str(self.default_output_file()))
        self.wait_var = tk.StringVar(value="5")
        self.interval_var = tk.StringVar(value="1.0")
        self.threshold_var = tk.StringVar(value="0.98")
        self.auto_detect_var = tk.BooleanVar(value=True)
        self.reverse_page_turn_var = tk.BooleanVar(value=False)
        self.keep_screenshots_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="Kindleで本を開いて、最初のページを表示してください。")
        self.progress_var = tk.DoubleVar(value=0.0)

        self.input_widgets: list[tk.Widget] = []
        self.build_widgets()

    @staticmethod
    def default_output_file() -> Path:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return default_output_dir() / f"kindle_{timestamp}.pdf"

    def build_widgets(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        main = ttk.Frame(self.root, padding=18)
        main.grid(row=0, column=0, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(4, weight=1)

        title = ttk.Label(main, text="Kindle2PDF", font=("Segoe UI", 20, "bold"))
        title.grid(row=0, column=0, sticky="w")
        subtitle = ttk.Label(
            main,
            text=(
                "Kindle for PCで表示中の本をページごとに撮影し、PDFにまとめます。\n"
                "開始後はマウスやキーボードを操作しないでください。"
            ),
            justify="left",
        )
        subtitle.grid(row=1, column=0, pady=(4, 14), sticky="w")

        settings = ttk.LabelFrame(main, text="撮影設定", padding=12)
        settings.grid(row=2, column=0, sticky="ew")
        settings.columnconfigure(1, weight=1)

        self.add_entry_row(settings, 0, "ページ数（最大）", self.pages_var, width=12)
        self.add_output_row(settings, 1)
        self.add_entry_row(settings, 2, "開始前の待機時間（秒）", self.wait_var, width=12)
        self.add_entry_row(settings, 3, "ページ送り間隔（秒）", self.interval_var, width=12)
        self.add_entry_row(settings, 4, "同じ画面の判定値", self.threshold_var, width=12)

        auto_check = ttk.Checkbutton(
            settings,
            text="最終ページを自動検知する",
            variable=self.auto_detect_var,
        )
        auto_check.grid(row=5, column=0, columnspan=3, pady=(8, 0), sticky="w")
        reverse_check = ttk.Checkbutton(
            settings,
            text="ページ送りを逆にする（左矢印キーで進む）",
            variable=self.reverse_page_turn_var,
        )
        reverse_check.grid(row=6, column=0, columnspan=3, pady=(4, 0), sticky="w")
        keep_check = ttk.Checkbutton(
            settings,
            text="撮影した一時画像を残す（通常は自動削除）",
            variable=self.keep_screenshots_var,
        )
        keep_check.grid(row=7, column=0, columnspan=3, pady=(4, 0), sticky="w")
        self.input_widgets.extend([auto_check, reverse_check, keep_check])

        note = ttk.Label(
            main,
            text=(
                "目安: ページ送り間隔は1.0～1.5秒。Kindleのウィンドウが見える状態で実行します。\n"
                "漫画など送り方向が逆の本では「ページ送りを逆にする」を選んでください。"
            ),
            foreground="#555555",
            justify="left",
        )
        note.grid(row=3, column=0, pady=(10, 8), sticky="w")

        log_frame = ttk.LabelFrame(main, text="実行ログ", padding=6)
        log_frame.grid(row=4, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_text = tk.Text(log_frame, height=12, wrap="word", state="disabled")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=log_scroll.set)

        status = ttk.Label(main, textvariable=self.status_var, anchor="w")
        status.grid(row=5, column=0, pady=(10, 3), sticky="ew")
        self.progress = ttk.Progressbar(
            main, variable=self.progress_var, maximum=100, mode="determinate"
        )
        self.progress.grid(row=6, column=0, sticky="ew")

        buttons = ttk.Frame(main)
        buttons.grid(row=7, column=0, pady=(12, 0), sticky="e")
        self.start_button = ttk.Button(buttons, text="撮影を開始", command=self.start_capture)
        self.start_button.grid(row=0, column=0, padx=(0, 8))
        self.stop_button = ttk.Button(
            buttons, text="停止してPDF作成", command=self.stop_capture, state="disabled"
        )
        self.stop_button.grid(row=0, column=1)

        self.input_widgets.extend(
            [
                self.start_button,
                self.stop_button,
            ]
        )

    def add_entry_row(
        self,
        parent: ttk.LabelFrame,
        row: int,
        label: str,
        variable: tk.StringVar,
        *,
        width: int,
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, padx=(0, 12), pady=4, sticky="w")
        entry = ttk.Entry(parent, textvariable=variable, width=width)
        entry.grid(row=row, column=1, columnspan=2, pady=4, sticky="ew")
        self.input_widgets.append(entry)

    def add_output_row(self, parent: ttk.LabelFrame, row: int) -> None:
        ttk.Label(parent, text="出力PDF").grid(
            row=row, column=0, padx=(0, 12), pady=4, sticky="w"
        )
        entry = ttk.Entry(parent, textvariable=self.output_var)
        entry.grid(row=row, column=1, pady=4, sticky="ew")
        browse = ttk.Button(parent, text="参照...", command=self.choose_output_file)
        browse.grid(row=row, column=2, padx=(8, 0), pady=4)
        self.input_widgets.extend([entry, browse])

    def choose_output_file(self) -> None:
        current = Path(self.output_var.get()).expanduser()
        selected = filedialog.asksaveasfilename(
            parent=self.root,
            title="PDFの保存先を選択",
            initialdir=str(current.parent),
            initialfile=current.name,
            defaultextension=".pdf",
            filetypes=[("PDFファイル", "*.pdf"), ("すべてのファイル", "*.*")],
        )
        if selected:
            self.output_var.set(str(ensure_pdf_suffix(Path(selected))))

    def set_input_state(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for widget in self.input_widgets:
            try:
                widget.configure(state=state)
            except tk.TclError:
                pass
        self.start_button.configure(state="normal" if enabled else "disabled")
        self.stop_button.configure(state="disabled" if enabled else "normal")

    def append_log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def schedule(self, callback: Callable[[], None]) -> None:
        if self.closing:
            return
        try:
            self.root.after(0, callback)
        except tk.TclError:
            pass

    def post_message(self, message: str) -> None:
        self.schedule(lambda: self.append_log(message))

    def post_progress(self, current: int, total: int) -> None:
        def update() -> None:
            percent = (current / total) * 100 if total else 0
            self.progress_var.set(min(100.0, percent))
            self.status_var.set(f"撮影中: {current}/{total}ページ")

        self.schedule(update)

    def parse_settings(self) -> tuple[int, Path, float, float, float]:
        try:
            pages = int(self.pages_var.get().strip())
            wait_time = float(self.wait_var.get().strip())
            interval = float(self.interval_var.get().strip())
            threshold = float(self.threshold_var.get().strip())
        except ValueError as exc:
            raise ValueError("ページ数、待機時間、間隔、判定値は数値で入力してください。") from exc

        if pages < 1:
            raise ValueError("ページ数は1以上で指定してください。")
        if wait_time < 0:
            raise ValueError("開始前の待機時間は0以上で指定してください。")
        if interval < 0.5:
            raise ValueError("ページ送り間隔は0.5秒以上にしてください。")
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("同じ画面の判定値は0.0から1.0の範囲で指定してください。")

        output_text = self.output_var.get().strip()
        if not output_text:
            raise ValueError("出力PDFを指定してください。")
        output = Path(output_text).expanduser()
        output = ensure_pdf_suffix(output)
        return pages, output, wait_time, interval, threshold

    def start_capture(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        try:
            pages, output, wait_time, interval, threshold = self.parse_settings()
        except ValueError as exc:
            messagebox.showerror("入力エラー", str(exc), parent=self.root)
            return

        try:
            output.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("保存先エラー", f"保存先を作成できません。\n{exc}", parent=self.root)
            return

        if output.exists() and not messagebox.askyesno(
            "上書き確認", f"既存のファイルを上書きしますか？\n{output}", parent=self.root
        ):
            return

        self.progress_var.set(0)
        self.status_var.set("準備中...")
        self.append_log("撮影を開始します。Kindleで本を開いてください。")
        self.stop_event = threading.Event()
        self.converter = Kindle2PDF(
            pages=pages,
            output_file=output,
            wait_time=wait_time,
            page_interval=interval,
            auto_detect_end=self.auto_detect_var.get(),
            similarity_threshold=threshold,
            page_turn_direction=(
                "left" if self.reverse_page_turn_var.get() else "right"
            ),
            stop_event=self.stop_event,
            message_callback=self.post_message,
            progress_callback=self.post_progress,
            duplicate_decision_callback=self.ask_duplicate_decision,
            confirm_callback=self.confirm_partial_pdf,
            keep_screenshots=self.keep_screenshots_var.get(),
            prompt_cleanup=False,
            console_output=False,
        )
        self.set_input_state(False)
        self.worker = threading.Thread(target=self.run_worker, daemon=True)
        self.worker.start()

    def run_worker(self) -> None:
        assert self.converter is not None
        success = self.converter.run()
        self.schedule(lambda: self.capture_finished(success))

    def capture_finished(self, success: bool) -> None:
        if self.closing:
            return
        converter = self.converter
        self.set_input_state(True)
        if success and converter:
            self.progress_var.set(100)
            self.status_var.set("完了")
            messagebox.showinfo(
                "完了", f"PDFを作成しました。\n{converter.output_file}", parent=self.root
            )
        elif converter and converter.error:
            self.status_var.set("エラー")
            messagebox.showerror(
                "実行エラー", f"処理に失敗しました。\n{converter.error}", parent=self.root
            )
        else:
            self.status_var.set("停止しました")
            self.append_log("処理を停止しました。")

    def stop_capture(self) -> None:
        if self.converter and self.worker and self.worker.is_alive():
            self.append_log("停止を要求しました。現在のページの処理を終えて停止します...")
            self.status_var.set("停止処理中...")
            self.converter.request_stop()
            self.stop_button.configure(state="disabled")

    def wait_for_ui_result(
        self,
        show_dialog: Callable[[Callable[[object], None]], None],
        default: object,
    ) -> object:
        """ワーカースレッドからTkのダイアログを安全に呼び出す。"""
        if self.closing:
            return default

        done = threading.Event()
        result: dict[str, object] = {}

        def resolve(value: object) -> None:
            if done.is_set():
                return
            result["value"] = value
            self.pending_resolver = None
            done.set()

        self.pending_resolver = resolve

        def open_dialog() -> None:
            if self.closing:
                resolve(default)
                return
            show_dialog(resolve)

        self.schedule(open_dialog)
        done.wait()
        return result.get("value", default)

    def ask_duplicate_decision(self, current_page: int, count: int) -> str:
        def show(resolve: Callable[[object], None]) -> None:
            dialog = tk.Toplevel(self.root)
            dialog.title("同じページを検知")
            dialog.transient(self.root)
            dialog.resizable(False, False)
            dialog.protocol("WM_DELETE_WINDOW", lambda: finish("stop"))

            frame = ttk.Frame(dialog, padding=18)
            frame.grid(row=0, column=0)
            ttk.Label(
                frame,
                text=(
                    f"同じ画面が{count}回連続しました。\n"
                    f"保存済みページ: {current_page - 1}ページ\n\n"
                    "最終ページに到達したか、Kindleの読み込みが止まった可能性があります。"
                ),
                justify="left",
            ).grid(row=0, column=0, columnspan=3, pady=(0, 14), sticky="w")

            buttons = ttk.Frame(frame)
            buttons.grid(row=1, column=0, columnspan=3, sticky="e")

            def finish(value: str) -> None:
                try:
                    dialog.grab_release()
                    dialog.destroy()
                except tk.TclError:
                    pass
                resolve(value)

            ttk.Button(buttons, text="終了してPDF作成", command=lambda: finish("continue")).grid(
                row=0, column=0, padx=4
            )
            ttk.Button(buttons, text="再開", command=lambda: finish("resume")).grid(
                row=0, column=1, padx=4
            )
            ttk.Button(buttons, text="中止", command=lambda: finish("stop")).grid(
                row=0, column=2, padx=4
            )
            dialog.grab_set()

        return str(self.wait_for_ui_result(show, "stop"))

    def confirm_partial_pdf(self, count: int, output: Path) -> bool:
        def show(resolve: Callable[[object], None]) -> None:
            answer = messagebox.askyesno(
                "途中停止の確認",
                f"{count}ページ分をPDFにしますか？\n\n保存先:\n{output}",
                parent=self.root,
            )
            resolve(answer)

        return bool(self.wait_for_ui_result(show, False))

    def on_close(self) -> None:
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(
                "終了確認",
                "撮影中です。停止してアプリを終了しますか？",
                parent=self.root,
            ):
                return
            self.closing = True
            if self.pending_resolver:
                self.pending_resolver(False)
            if self.converter:
                self.converter.request_stop()
            self.root.after(100, self.close_when_finished)
            return
        self.root.destroy()

    def close_when_finished(self) -> None:
        if self.worker and self.worker.is_alive():
            self.root.after(100, self.close_when_finished)
        else:
            self.root.destroy()


def main() -> None:
    root = tk.Tk()
    try:
        root.iconname("Kindle2PDF")
    except tk.TclError:
        pass
    Kindle2PDFApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
