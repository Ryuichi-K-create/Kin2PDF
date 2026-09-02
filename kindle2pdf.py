#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Kindle2PDF - Kindle for PC の表示をページごとに撮影してPDFにするツール。

このファイルは、コマンドライン版とGUI版の両方から利用する共通処理を
提供します。Kindleの内部データを読み取るのではなく、画面に表示された
内容を撮影します。
"""

from __future__ import annotations

import argparse
import ctypes
import os
import signal
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import fitz  # PyMuPDF
import pyautogui
import win32con
import win32gui
import win32process
from PIL import Image


MessageCallback = Callable[[str], None]
ProgressCallback = Callable[[int, int], None]
DuplicateDecisionCallback = Callable[[int, int], str]
ConfirmCallback = Callable[[int, Path], bool]


def enable_dpi_awareness() -> None:
    """Windowsの表示倍率による撮影範囲のずれを防ぐ。"""
    if sys.platform != "win32":
        return
    try:
        # Windows 10 1703以降。モニターごとの倍率にも対応する。
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except (AttributeError, OSError):
        pass
    try:
        # 古いWindows向けの代替手段。
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


enable_dpi_awareness()


def default_output_dir() -> Path:
    """ユーザーごとの既定の保存先を返す。"""
    documents = Path.home() / "Documents"
    return documents / "Kindle2PDF"


def ensure_pdf_suffix(path: Path) -> Path:
    """拡張子がなければ .pdf を付ける。"""
    if path.suffix.lower() != ".pdf":
        return path.with_suffix(".pdf")
    return path


def resolve_output_file(output: Optional[str], output_dir: str | Path) -> Path:
    """CLIまたはGUIの指定から、絶対パスの出力先を作る。"""
    output_directory = Path(output_dir).expanduser()
    if output:
        output_path = Path(output).expanduser()
        if not output_path.is_absolute():
            output_path = output_directory / output_path
    else:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = output_directory / f"kindle_{timestamp}.pdf"
    return ensure_pdf_suffix(output_path)


class Kindle2PDF:
    """Kindleウィンドウの撮影とPDF作成を行う共通処理。"""

    def __init__(
        self,
        pages: int,
        output_file: str | Path,
        wait_time: float = 3,
        page_interval: float = 1.0,
        auto_detect_end: bool = False,
        similarity_threshold: float = 0.98,
        page_turn_direction: str = "right",
        *,
        stop_event: Optional[threading.Event] = None,
        message_callback: Optional[MessageCallback] = None,
        progress_callback: Optional[ProgressCallback] = None,
        duplicate_decision_callback: Optional[DuplicateDecisionCallback] = None,
        confirm_callback: Optional[ConfirmCallback] = None,
        keep_screenshots: bool = False,
        prompt_cleanup: bool = True,
        console_output: bool = True,
    ) -> None:
        if pages < 1:
            raise ValueError("ページ数は1以上で指定してください。")
        if wait_time < 0:
            raise ValueError("開始前の待機時間は0以上で指定してください。")
        if page_interval <= 0:
            raise ValueError("ページ間隔は0より大きい値で指定してください。")
        if not 0.0 <= similarity_threshold <= 1.0:
            raise ValueError("類似度閾値は0.0から1.0の範囲で指定してください。")
        if page_turn_direction not in {"right", "left"}:
            raise ValueError("ページ送り方向は right または left を指定してください。")

        self.pages = pages
        self.output_file = ensure_pdf_suffix(Path(output_file).expanduser())
        self.wait_time = wait_time
        self.page_interval = page_interval
        self.auto_detect_end = auto_detect_end
        self.similarity_threshold = similarity_threshold
        self.page_turn_direction = page_turn_direction

        self.stop_event = stop_event or threading.Event()
        self.message_callback = message_callback
        self.progress_callback = progress_callback
        self.duplicate_decision_callback = duplicate_decision_callback
        self.confirm_callback = confirm_callback
        self.keep_screenshots = keep_screenshots
        self.prompt_cleanup = prompt_cleanup
        self.console_output = console_output

        # 実行場所に依存しない一時フォルダを使う。配布版をProgram Filesや
        # デスクトップから起動しても、書き込み権限で失敗しにくくするため。
        self.temp_dir = Path(tempfile.mkdtemp(prefix="kindle2pdf_"))
        self.screenshots: list[Path] = []
        self.interrupted = False
        self.last_screenshot_data: Optional[bytes] = None
        self.duplicate_count = 0
        self.last_similarity: Optional[float] = None
        self.kindle_hwnd: Optional[int] = None
        self.capture_region: Optional[tuple[int, int, int, int]] = None
        self.error: Optional[Exception] = None
        self.pdf_created = False

        # Ctrl+CはCLIのメインスレッドでだけ登録する。GUIは別スレッドで
        # 撮影するため、signal.signalを呼ぶと例外になる。
        if threading.current_thread() is threading.main_thread():
            try:
                signal.signal(signal.SIGINT, self.signal_handler)
            except (OSError, ValueError):
                pass

    def emit(self, message: str) -> None:
        """CLI出力とGUIログ通知を共通化する。"""
        if self.console_output:
            print(message)
        if self.message_callback:
            try:
                self.message_callback(message)
            except Exception:
                # UIのログ通知が失敗しても、撮影処理自体は続ける。
                pass

    def signal_handler(self, _sig: int, _frame: object) -> None:
        """Ctrl+Cまたは停止要求を受け取る。"""
        self.emit("\n中断要求を受け取りました。現在の処理を停止します...")
        self.interrupted = True
        self.stop_event.set()

    def request_stop(self) -> None:
        """GUIの停止ボタンから呼び出す。"""
        self.interrupted = True
        self.stop_event.set()

    def wait_interruptibly(self, seconds: float) -> bool:
        """待機中にも停止要求を受け付ける。"""
        if self.stop_event.wait(max(0.0, seconds)):
            self.interrupted = True
            return False
        return True

    def find_kindle_window(self) -> int:
        """Kindle for PCのウィンドウを検索して前面に出す。"""

        def callback(hwnd: int, windows: list[tuple[int, str]]) -> bool:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            try:
                title = win32gui.GetWindowText(hwnd)
            except Exception:
                title = ""
            if "Kindle" not in title:
                return True

            # GUI自身のタイトルも「Kindle2PDF」で条件に一致するため、
            # 自プロセスのウィンドウは必ず除外する。これをしないと、
            # GUIに右矢印キーを送り続けて同じ画面を撮影してしまう。
            if "Kindle2PDF" in title:
                return True
            try:
                _thread_id, process_id = win32process.GetWindowThreadProcessId(hwnd)
                if process_id == os.getpid():
                    return True
            except Exception:
                # PID取得に失敗した場合も、タイトル除外はすでに行っている。
                pass

            windows.append((hwnd, title))
            return True

        windows: list[tuple[int, str]] = []
        win32gui.EnumWindows(callback, windows)

        if not windows:
            raise RuntimeError(
                "Kindle for PCのウィンドウが見つかりません。"
                "Kindleを起動して本を開いてください。"
            )

        hwnd, title = windows[0]
        self.kindle_hwnd = hwnd
        self.emit(f"見つかったウィンドウ: {title or 'Kindle'}")

        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
        if not self.wait_interruptibly(0.5):
            return hwnd

        self.capture_region = self.get_client_region(hwnd)
        return hwnd

    @staticmethod
    def get_client_region(hwnd: int) -> tuple[int, int, int, int]:
        """Kindleのクライアント領域を画面座標の(region)に変換する。"""
        left, top, right, bottom = win32gui.GetClientRect(hwnd)
        screen_left, screen_top = win32gui.ClientToScreen(hwnd, (left, top))
        screen_right, screen_bottom = win32gui.ClientToScreen(hwnd, (right, bottom))
        width = screen_right - screen_left
        height = screen_bottom - screen_top
        if width <= 0 or height <= 0:
            raise RuntimeError("Kindleウィンドウの表示領域を取得できません。")
        return screen_left, screen_top, width, height

    def take_screenshot(self, page_num: int) -> Path:
        """Kindleのクライアント領域を撮影して保存する。"""
        if self.capture_region is None:
            raise RuntimeError("撮影対象のKindleウィンドウが準備されていません。")

        screenshot_path = self.temp_dir / f"page_{page_num:05d}.png"
        screenshot = pyautogui.screenshot(region=self.capture_region)
        screenshot.save(screenshot_path)
        self.emit(f"ページ {page_num}/{self.pages} をキャプチャしました")
        return screenshot_path

    @staticmethod
    def image_signature(img_path: Path) -> bytes:
        """画像比較用に縮小したグレースケール画像を返す。"""
        with Image.open(img_path) as img:
            resized = img.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
            return resized.tobytes()

    def is_duplicate_page(self, img_path: Path) -> bool:
        """前回の画面との類似度を判定する。"""
        if not self.auto_detect_end:
            return False

        current = self.image_signature(img_path)
        if self.last_screenshot_data is None:
            self.last_screenshot_data = current
            self.last_similarity = None
            return False

        total_difference = sum(
            abs(current_value - previous_value)
            for current_value, previous_value in zip(current, self.last_screenshot_data)
        )
        max_difference = len(current) * 255
        similarity = 1.0 - (total_difference / max_difference)
        self.last_similarity = similarity

        if similarity >= self.similarity_threshold:
            self.duplicate_count += 1
            self.emit(
                f"同じページを検出しました（{self.duplicate_count}回目、"
                f"類似度 {similarity:.3f}）"
            )
            return True

        self.last_screenshot_data = current
        self.duplicate_count = 0
        return False

    def remove_screenshot(self, screenshot_path: Path) -> None:
        try:
            screenshot_path.unlink(missing_ok=True)
        except OSError as exc:
            self.emit(f"警告: 一時画像を削除できませんでした: {exc}")

    def next_page(self) -> bool:
        """設定された矢印キーで次のページに進む。"""
        pyautogui.press(self.page_turn_direction)
        return self.wait_interruptibly(self.page_interval)

    def ask_on_duplicate_detection(self, current_page: int) -> str:
        """同じページが続いた場合の確認を行う。"""
        if self.duplicate_decision_callback:
            try:
                choice = self.duplicate_decision_callback(
                    current_page, self.duplicate_count
                )
                if choice in {"continue", "resume", "stop"}:
                    return choice
            except Exception as exc:
                self.emit(f"確認ダイアログでエラーが発生しました: {exc}")
            return "stop"

        self.emit("\n同じページが連続して検出されました。")
        self.emit(f"現在の保存済みページ数: {len(self.screenshots)}")
        self.emit("[y] 終了してPDF作成  [r] 再開  [n] 中止")
        while True:
            response = input("選択 (y/r/n): ").strip().lower()
            if response in {"y", "yes", "はい"}:
                return "continue"
            if response in {"r", "resume", "再開"}:
                return "resume"
            if response in {"n", "no", "いいえ", "中止"}:
                return "stop"
            self.emit("'y'、'r'、または 'n' で回答してください。")

    def capture_pages(self) -> bool:
        """ページを撮影する。戻り値は指定枚数まで正常に完了したか。"""
        self.emit(f"\n{self.wait_time:g}秒後に撮影を開始します。Kindleを準備してください。")
        if not self.wait_interruptibly(self.wait_time):
            return False

        self.find_kindle_window()
        self.emit(f"撮影を開始します（最大{self.pages}ページ）")
        direction_label = "左" if self.page_turn_direction == "left" else "右"
        self.emit(f"ページ送り: {direction_label}矢印キー")
        if self.auto_detect_end:
            self.emit("最終ページ自動検知: 有効")
        self.emit("停止する場合は停止ボタン、または Ctrl+C を使ってください。")

        page = 1
        while page <= self.pages:
            if self.stop_event.is_set() or self.interrupted:
                self.emit(f"{len(self.screenshots)}ページまで撮影しました。")
                return False

            screenshot_path = self.take_screenshot(page)
            duplicate = self.is_duplicate_page(screenshot_path)
            if duplicate:
                # 重複画面はPDFに入れない。
                self.remove_screenshot(screenshot_path)
                if self.duplicate_count >= 2:
                    self.emit(
                        f"同じページが{self.duplicate_count}回連続しました。"
                    )
                    choice = self.ask_on_duplicate_detection(page)
                    if choice == "continue":
                        self.emit(
                            f"最終ページと判断しました。実際のページ数: "
                            f"{len(self.screenshots)}ページ"
                        )
                        return True
                    if choice == "resume":
                        self.emit("5秒待機して撮影を再開します。")
                        self.duplicate_count = 0
                        self.last_screenshot_data = None
                        if not self.wait_interruptibly(5):
                            return False
                        self.find_kindle_window()
                        continue
                    self.emit("撮影を中止しました。")
                    return False
            else:
                self.screenshots.append(screenshot_path)
                if self.progress_callback:
                    try:
                        self.progress_callback(len(self.screenshots), self.pages)
                    except Exception:
                        pass

            if page < self.pages and not self.next_page():
                self.emit(f"{len(self.screenshots)}ページまで撮影しました。")
                return False
            page += 1

        self.emit("撮影が完了しました。")
        return True

    def create_pdf(self) -> bool:
        """撮影した画像からPDFを作成する。"""
        if not self.screenshots:
            self.emit("キャプチャされた画像がありません。")
            return False

        self.output_file.parent.mkdir(parents=True, exist_ok=True)
        self.emit(f"\nPDFを作成中: {self.output_file}")
        pdf_document = fitz.open()
        try:
            for index, img_path in enumerate(self.screenshots, 1):
                self.emit(f"画像 {index}/{len(self.screenshots)} を処理中...")
                with Image.open(img_path) as img:
                    img_width, img_height = img.size
                page = pdf_document.new_page(width=img_width, height=img_height)
                page.insert_image(page.rect, filename=str(img_path))
            pdf_document.save(str(self.output_file))
        finally:
            pdf_document.close()

        self.pdf_created = True
        self.emit(f"PDFの作成が完了しました: {self.output_file}")
        return True

    def cleanup(self) -> None:
        """一時画像と一時フォルダを削除する。"""
        for img_path in list(self.temp_dir.glob("*.png")):
            try:
                img_path.unlink(missing_ok=True)
            except OSError as exc:
                self.emit(f"警告: {img_path} の削除に失敗しました: {exc}")

        try:
            self.temp_dir.rmdir()
        except OSError:
            # 既に削除済み、または保持対象のファイルがある場合は無視する。
            pass

    def cleanup_with_confirmation(self) -> None:
        """設定に応じて一時ファイルを削除、または保持する。"""
        remaining_files = list(self.temp_dir.glob("*.png"))
        if not remaining_files:
            self.cleanup()
            return

        if self.keep_screenshots:
            self.emit(f"一時画像を保持しました: {self.temp_dir}")
            return

        if not self.prompt_cleanup:
            self.cleanup()
            return

        self.emit(f"一時フォルダに{len(remaining_files)}個の画像があります。")
        while True:
            response = input("これらを削除しますか？ (y/n): ").strip().lower()
            if response in {"y", "yes", "はい"}:
                self.cleanup()
                return
            if response in {"n", "no", "いいえ"}:
                self.emit(f"画像を保持しました: {self.temp_dir}")
                return
            self.emit("'y' または 'n' で回答してください。")

    def ask_create_pdf(self) -> bool:
        """途中で停止した場合にPDFを作るか確認する。"""
        if not self.screenshots:
            return False
        if self.confirm_callback:
            try:
                return bool(self.confirm_callback(len(self.screenshots), self.output_file))
            except Exception as exc:
                self.emit(f"PDF作成確認でエラーが発生しました: {exc}")
                return False

        self.emit(f"現在{len(self.screenshots)}ページ分の画像があります。")
        while True:
            response = input("ここまでをPDFにしますか？ (y/n): ").strip().lower()
            if response in {"y", "yes", "はい"}:
                return True
            if response in {"n", "no", "いいえ"}:
                return False
            self.emit("'y' または 'n' で回答してください。")

    def run(self) -> bool:
        """撮影からPDF作成までを実行する。成功時にTrueを返す。"""
        success = False
        try:
            completed = self.capture_pages()
            if self.screenshots:
                should_create_pdf = completed or self.ask_create_pdf()
                if should_create_pdf:
                    success = self.create_pdf()
                else:
                    self.emit("PDF作成をキャンセルしました。")
            else:
                self.emit("撮影されたページがありません。")
        except KeyboardInterrupt:
            self.interrupted = True
            self.stop_event.set()
            self.emit("キーボード割り込みを受信しました。")
            if self.screenshots and self.ask_create_pdf():
                success = self.create_pdf()
        except Exception as exc:
            self.error = exc
            self.emit(f"エラーが発生しました: {exc}")
            if self.console_output:
                import traceback

                traceback.print_exc()
            if self.screenshots and self.ask_create_pdf():
                success = self.create_pdf()
        finally:
            self.cleanup_with_confirmation()
        return success


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Kindle for PCの書籍を自動スクリーンショットでPDF化するツール",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用例:
  python kindle2pdf.py -p 100 -o my_book.pdf
  python kindle2pdf.py -p 500 -o book.pdf -a -i 1.0
  python kindle2pdf.py -p 200 -o book.pdf -d "D:\\Books"

注意:
  - 実行前にKindle for PCで本を開き、最初のページを表示してください
  - 実行中はマウスやキーボードを操作しないでください
  - ページ間隔は0.5秒以上を推奨します
        """,
    )
    parser.add_argument(
        "-p", "--pages", type=int, required=True, help="キャプチャするページ数"
    )
    parser.add_argument(
        "-o",
        "--output",
        type=str,
        default=None,
        help="出力PDFファイル名（省略時は日時から自動生成）",
    )
    parser.add_argument(
        "-d",
        "--output-dir",
        type=str,
        default=str(default_output_dir()),
        help="出力ディレクトリ",
    )
    parser.add_argument(
        "-w", "--wait", type=float, default=3, help="開始前の待機時間（秒）"
    )
    parser.add_argument(
        "-i", "--interval", type=float, default=1.0, help="ページ間隔（秒）"
    )
    parser.add_argument(
        "-a",
        "--auto-detect",
        action="store_true",
        help="最終ページを自動検知する",
    )
    parser.add_argument(
        "-t",
        "--threshold",
        type=float,
        default=0.98,
        help="最終ページ判定の類似度閾値（0.0-1.0）",
    )
    parser.add_argument(
        "--reverse-page-turn",
        action="store_true",
        help="ページ送りを逆にし、左矢印キーで次のページへ進む",
    )
    parser.add_argument(
        "--keep-screenshots",
        action="store_true",
        help="一時スクリーンショットを削除せず保持する",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    output_file = resolve_output_file(args.output, args.output_dir)

    try:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        converter = Kindle2PDF(
            pages=args.pages,
            output_file=output_file,
            wait_time=args.wait,
            page_interval=args.interval,
            auto_detect_end=args.auto_detect,
            similarity_threshold=args.threshold,
            page_turn_direction="left" if args.reverse_page_turn else "right",
            keep_screenshots=args.keep_screenshots,
            console_output=True,
        )
    except (OSError, ValueError) as exc:
        print(f"設定エラー: {exc}", file=sys.stderr)
        return 2

    print("=" * 60)
    print("Kindle2PDF - 自動スクリーンショットツール")
    print("=" * 60)
    print(f"ページ数: {args.pages}（最大値）")
    print(f"出力ファイル: {output_file}")
    print(f"待機時間: {args.wait:g}秒")
    print(f"ページ間隔: {args.interval:g}秒")
    print(f"ページ送り: {'左' if args.reverse_page_turn else '右'}矢印キー")
    print(f"最終ページ自動検知: {'有効' if args.auto_detect else '無効'}")
    print("=" * 60)
    return 0 if converter.run() else 1


if __name__ == "__main__":
    raise SystemExit(main())
