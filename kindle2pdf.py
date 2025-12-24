#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Kindle2PDF - Kindle for PCの書籍を自動スクリーンショットでPDF化するツール
"""

import argparse
import os
import sys
import time
import signal
from pathlib import Path
from datetime import datetime
import hashlib

import pyautogui
import win32gui
import win32con
from PIL import Image
import fitz  # PyMuPDF


class Kindle2PDF:
    def __init__(self, pages, output_file, wait_time=3, page_interval=1.5, auto_detect_end=False, similarity_threshold=0.98):
        """
        Parameters:
        -----------
        pages : int
            変換するページ数（最大値）
        output_file : str
            出力PDFファイル名
        wait_time : int
            開始前の待機時間（秒）
        page_interval : float
            ページめくりの間隔（秒）
        auto_detect_end : bool
            最終ページを自動検知するか
        similarity_threshold : float
            最終ページ判定の類似度閾値（0.0-1.0）
        """
        self.pages = pages
        self.output_file = output_file
        self.wait_time = wait_time
        self.page_interval = page_interval
        self.auto_detect_end = auto_detect_end
        self.similarity_threshold = similarity_threshold
        
        # 一時フォルダの作成
        self.temp_dir = Path("temp_screenshots")
        self.temp_dir.mkdir(exist_ok=True)
        
        self.screenshots = []
        self.interrupted = False
        self.last_screenshot_hash = None
        self.duplicate_count = 0
        
        # Ctrl+Cのシグナルハンドラを設定
        signal.signal(signal.SIGINT, self.signal_handler)
    
    def signal_handler(self, sig, frame):
        """Ctrl+C割り込み時の処理"""
        print("\n\n中断シグナルを受信しました...")
        self.interrupted = True
    
    def find_kindle_window(self):
        """Kindle for PCのウィンドウを検索してアクティブにする"""
        def callback(hwnd, windows):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if "Kindle" in title:
                    windows.append((hwnd, title))
            return True
        
        windows = []
        win32gui.EnumWindows(callback, windows)
        
        if not windows:
            raise Exception("Kindle for PCのウィンドウが見つかりません。アプリを起動して書籍を開いてください。")
        
        # 最初に見つかったKindleウィンドウをアクティブにする
        hwnd = windows[0][0]
        print(f"見つかったウィンドウ: {windows[0][1]}")
        
        # ウィンドウを前面に表示
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
        time.sleep(0.5)
        
        return hwnd
    
    def take_screenshot(self, page_num):
        """スクリーンショットを撮影して保存"""
        screenshot_path = self.temp_dir / f"page_{page_num:04d}.png"
        screenshot = pyautogui.screenshot()
        screenshot.save(screenshot_path)
        self.screenshots.append(screenshot_path)
        print(f"ページ {page_num}/{self.pages} をキャプチャしました")
        return screenshot_path
    
    def calculate_image_hash(self, img_path):
        """画像のハッシュ値を計算（重複検知用）"""
        with Image.open(img_path) as img:
            # 画像を小さくリサイズして比較を高速化
            img_resized = img.resize((16, 16), Image.Resampling.LANCZOS)
            # グレースケールに変換
            img_gray = img_resized.convert('L')
            # ハッシュ計算
            img_hash = hashlib.md5(img_gray.tobytes()).hexdigest()
            return img_hash
    
    def is_duplicate_page(self, img_path):
        """前のページと同じかどうかをチェック"""
        if not self.auto_detect_end:
            return False
        
        current_hash = self.calculate_image_hash(img_path)
        
        if self.last_screenshot_hash is None:
            self.last_screenshot_hash = current_hash
            return False
        
        # ハッシュが同じなら重複
        if current_hash == self.last_screenshot_hash:
            self.duplicate_count += 1
            print(f"⚠️  同じページを検出しました（{self.duplicate_count}回目）")
            return True
        else:
            self.last_screenshot_hash = current_hash
            self.duplicate_count = 0
            return False
    
    def next_page(self):
        """次のページに進む（右矢印キーを押す）"""
        pyautogui.press('right')
        time.sleep(self.page_interval)
    
    def ask_on_duplicate_detection(self, current_page):
        """同じページ検知時の確認"""
        print("\n" + "=" * 60)
        print("⚠️  同じページが連続して検出されました")
        print("=" * 60)
        print("これは以下のいずれかの可能性があります：")
        print("  1. 実際に最終ページに到達した")
        print("  2. 他の画面を触ってページめくりが止まった")
        print("  3. Kindleの読み込みが遅れている")
        print("\n現在のページ数:", current_page - 1)
        print("\n選択してください：")
        print("  [y] このままPDF作成を続行")
        print("  [r] キャプチャを再開（数秒待機後、現在のページから続行）")
        print("  [n] 中止してPDF作成の確認へ")
        
        while True:
            response = input("\n選択 (y/r/n): ").strip().lower()
            if response in ['y', 'yes', 'はい']:
                return 'continue'
            elif response in ['r', 'resume', '再開']:
                return 'resume'
            elif response in ['n', 'no', 'いいえ', '中止']:
                return 'stop'
            else:
                print("'y'（続行）、'r'（再開）、または 'n'（中止）で回答してください。")
    
    def capture_pages(self):
        """ページをキャプチャするメインループ"""
        print(f"\n{self.wait_time}秒後に開始します。Kindleアプリを表示してください...")
        time.sleep(self.wait_time)
        
        # Kindleウィンドウを検索してアクティブにする
        self.find_kindle_window()
        
        print(f"\nキャプチャを開始します（最大{self.pages}ページ）")
        if self.auto_detect_end:
            print("📖 最終ページ自動検知: 有効")
        print("中断する場合は Ctrl+C を押してください\n")
        
        completed = False
        page = 1
        
        while page <= self.pages:
            if self.interrupted:
                print(f"\n⚠️  {page - 1}ページまでキャプチャしました。")
                break
            
            # スクリーンショットを撮影
            screenshot_path = self.take_screenshot(page)
            
            # 最終ページ検知（2回連続で同じページが検出されたら確認）
            if self.is_duplicate_page(screenshot_path):
                if self.duplicate_count >= 2:
                    print(f"\n📕 同じページが {self.duplicate_count} 回連続で検出されました")
                    
                    # ユーザーに確認
                    choice = self.ask_on_duplicate_detection(page)
                    
                    if choice == 'continue':
                        # このまま終了してPDF作成
                        print("\nPDF作成を続行します...")
                        # 最後の重複画像を削除
                        if screenshot_path.exists():
                            screenshot_path.unlink()
                        self.screenshots.pop()
                        print(f"実際のページ数: {page - 1}ページ")
                        completed = True
                        break
                    elif choice == 'resume':
                        # 再開：重複カウントをリセットして続行
                        print("\n⏸️  5秒待機します。Kindleウィンドウを確認してください...")
                        time.sleep(5)
                        self.duplicate_count = 0
                        self.last_screenshot_hash = None
                        # 重複画像を削除
                        if screenshot_path.exists():
                            screenshot_path.unlink()
                        self.screenshots.pop()
                        print("\n再開します...\n")
                        # ウィンドウを再度アクティブ化
                        self.find_kindle_window()
                        continue  # 同じページ番号でもう一度
                    else:  # 'stop'
                        # 中止
                        print("\nキャプチャを中止します...")
                        # 最後の重複画像を削除
                        if screenshot_path.exists():
                            screenshot_path.unlink()
                        self.screenshots.pop()
                        break
            
            # 次のページへ
            if page < self.pages:
                self.next_page()
            
            page += 1
        else:
            # whileループが正常に終了（breakしなかった）
            completed = True
        
        if completed:
            print("\nキャプチャが完了しました。")
        
        return completed
    
    def create_pdf(self):
        """キャプチャした画像からPDFを作成"""
        if not self.screenshots:
            print("キャプチャされた画像がありません。")
            return False
        
        print(f"\nPDFを作成中: {self.output_file}")
        
        # PDFドキュメントを作成
        pdf_document = fitz.open()
        
        for i, img_path in enumerate(self.screenshots, 1):
            print(f"画像 {i}/{len(self.screenshots)} を処理中...")
            
            # 画像を開いてサイズを取得
            with Image.open(img_path) as img:
                img_width, img_height = img.size
            
            # 画像サイズに合わせた新しいページを作成
            page = pdf_document.new_page(width=img_width, height=img_height)
            
            # ページに画像を挿入（ページ全体に表示）
            page.insert_image(page.rect, filename=str(img_path))
        
        # PDFを保存
        pdf_document.save(self.output_file)
        pdf_document.close()
        
        print(f"✓ PDFの作成が完了しました: {self.output_file}")
        return True
    
    def cleanup(self):
        """一時ファイルをクリーンアップ"""
        print("\n一時ファイルをクリーンアップ中...")
        
        for img_path in self.screenshots:
            try:
                if img_path.exists():
                    img_path.unlink()
            except Exception as e:
                print(f"警告: {img_path} の削除に失敗しました: {e}")
        
        # 一時ディレクトリを削除
        try:
            if self.temp_dir.exists() and not list(self.temp_dir.iterdir()):
                self.temp_dir.rmdir()
                print("✓ クリーンアップが完了しました")
        except Exception as e:
            print(f"警告: 一時ディレクトリの削除に失敗しました: {e}")
    
    def cleanup_with_confirmation(self):
        """確認付きクリーンアップ"""
        if self.screenshots and self.temp_dir.exists():
            # 一時ファイルが残っている場合は削除するか確認
            remaining_files = list(self.temp_dir.glob("*.png"))
            if remaining_files:
                print(f"\n一時フォルダに {len(remaining_files)} 個のスクリーンショットが残っています。")
                while True:
                    response = input("これらを削除しますか？ (y/n): ").strip().lower()
                    if response in ['y', 'yes', 'はい']:
                        self.cleanup()
                        break
                    elif response in ['n', 'no', 'いいえ']:
                        print(f"スクリーンショットは {self.temp_dir} に保存されています。")
                        break
                    else:
                        print("'y' または 'n' で回答してください。")
            else:
                self.cleanup()
        else:
            self.cleanup()
    
    def ask_create_pdf(self):
        """PDF作成するかどうかをユーザーに確認"""
        if not self.screenshots:
            return False
        
        print(f"\n現在 {len(self.screenshots)} ページ分のスクリーンショットがあります。")
        while True:
            response = input("これらの画像からPDFを作成しますか？ (y/n): ").strip().lower()
            if response in ['y', 'yes', 'はい']:
                return True
            elif response in ['n', 'no', 'いいえ']:
                print("PDF作成をスキップします。")
                return False
            else:
                print("'y' または 'n' で回答してください。")
    
    def run(self):
        """メイン実行関数"""
        try:
            # ページをキャプチャ
            completed = self.capture_pages()
            
            # PDFを作成
            if self.screenshots:
                should_create_pdf = True
                
                # 中断された場合は確認を求める
                if not completed:
                    print("\n" + "=" * 60)
                    print("⚠️  キャプチャが途中で中断されました")
                    print("=" * 60)
                    should_create_pdf = self.ask_create_pdf()
                
                if should_create_pdf:
                    self.create_pdf()
                else:
                    print("\nPDF作成をキャンセルしました。")
                    print("スクリーンショットは一時フォルダに保存されています。")
            
        except KeyboardInterrupt:
            print("\n\nキーボード割り込みを受信しました。")
            # 中断時もPDF作成の確認を行う
            if self.screenshots:
                if self.ask_create_pdf():
                    self.create_pdf()
        except Exception as e:
            print(f"\nエラーが発生しました: {e}")
            import traceback
            traceback.print_exc()
        finally:
            # クリーンアップは最後に実行するか確認
            self.cleanup_with_confirmation()


def main():
    parser = argparse.ArgumentParser(
        description="Kindle for PCの書籍を自動スクリーンショットでPDF化するツール",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用例:
  python kindle2pdf.py -p 100 -o my_book.pdf
  python kindle2pdf.py -p 50 -o chapter1.pdf -w 5 -i 2.0
  python kindle2pdf.py -p 500 -o book.pdf -a -i 0.8    # 最終ページ自動検知、高速
  python kindle2pdf.py -p 200 -o book.pdf -d "D:\\Books"  # 出力先を変更

注意:
  - 実行前にKindle for PCで書籍を開いておいてください
  - 待機時間中にKindleウィンドウを最前面に表示してください
  - 全画面モードではなく、ウィンドウモードで実行することを推奨します
  - ページめくり間隔は0.5秒以上を推奨（速すぎるとページ読み込みが追いつきません）
        """
    )
    
    parser.add_argument(
        '-p', '--pages',
        type=int,
        required=True,
        help='キャプチャするページ数'
    )
    
    parser.add_argument(
        '-o', '--output',
        type=str,
        default=None,
        help='出力PDFファイル名（デフォルト: kindle_YYYYMMDD_HHMMSS.pdf）'
    )
    
    parser.add_argument(
        '-d', '--output-dir',
        type=str,
        default=r"C:\Users\Scent\Documents\その他\Mybooks",
        help='出力ディレクトリ（デフォルト: C:\\Users\\Scent\\Documents\\その他\\Mybooks）'
    )
    
    parser.add_argument(
        '-w', '--wait',
        type=int,
        default=3,
        help='開始前の待機時間（秒、デフォルト: 3）'
    )
    
    parser.add_argument(
        '-i', '--interval',
        type=float,
        default=1.5,
        help='ページめくりの間隔（秒、デフォルト: 1.5、推奨範囲: 0.5-2.0）'
    )
    
    parser.add_argument(
        '-a', '--auto-detect',
        action='store_true',
        help='最終ページを自動検知する（指定ページ数より少ない場合でも自動停止）'
    )
    
    parser.add_argument(
        '-t', '--threshold',
        type=float,
        default=0.98,
        help='最終ページ判定の類似度閾値（0.0-1.0、デフォルト: 0.98）'
    )
    
    args = parser.parse_args()
    
    # 出力ディレクトリの確認と作成
    output_dir = Path(args.output_dir)
    if not output_dir.exists():
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            print(f"出力ディレクトリを作成しました: {output_dir}")
        except Exception as e:
            print(f"エラー: 出力ディレクトリの作成に失敗しました: {e}")
            sys.exit(1)
    
    # 出力ファイル名の設定
    if args.output is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_filename = f"kindle_{timestamp}.pdf"
    else:
        output_filename = args.output
    
    # 拡張子チェック
    if not output_filename.lower().endswith('.pdf'):
        output_filename += '.pdf'
    
    # 完全なパスを作成
    output_file = str(output_dir / output_filename)
    
    print("=" * 60)
    print("Kindle2PDF - 自動スクリーンショットツール")
    print("=" * 60)
    print(f"ページ数: {args.pages}（最大値）")
    print(f"出力ファイル: {output_file}")
    print(f"待機時間: {args.wait}秒")
    print(f"ページ間隔: {args.interval}秒")
    print(f"最終ページ自動検知: {'有効' if args.auto_detect else '無効'}")
    print("=" * 60)
    
    # 実行
    converter = Kindle2PDF(
        pages=args.pages,
        output_file=output_file,
        wait_time=args.wait,
        page_interval=args.interval,
        auto_detect_end=args.auto_detect,
        similarity_threshold=args.threshold
    )
    
    converter.run()


if __name__ == "__main__":
    main()
