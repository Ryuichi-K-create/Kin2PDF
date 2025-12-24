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
        print("\n\n中断シグナルを受信しました。安全に終了します...")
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
        
        for page in range(1, self.pages + 1):
            if self.interrupted:
                print(f"\n{page - 1}ページまでキャプチャしました。")
                break
            
            # スクリーンショットを撮影
            screenshot_path = self.take_screenshot(page)
            
            # 最終ページ検知（2回連続で同じページが検出されたら終了）
            if self.is_duplicate_page(screenshot_path):
                if self.duplicate_count >= 2:
                    print(f"\n📕 最終ページを検出しました！")
                    print(f"実際のページ数: {page - 1}ページ")
                    # 最後の重複画像を削除
                    if screenshot_path.exists():
                        screenshot_path.unlink()
                    self.screenshots.pop()
                    break
            
            # 最後のページでなければ次のページへ
            if page < self.pages:
                self.next_page()
        
        print("\nキャプチャが完了しました。")
    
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
    
    def run(self):
        """メイン実行関数"""
        try:
            # ページをキャプチャ
            self.capture_pages()
            
            # PDFを作成
            if self.screenshots:
                self.create_pdf()
            
        except KeyboardInterrupt:
            print("\n\nキーボード割り込みを受信しました。")
        except Exception as e:
            print(f"\nエラーが発生しました: {e}")
            import traceback
            traceback.print_exc()
        finally:
            # クリーンアップ
            self.cleanup()


def main():
    parser = argparse.ArgumentParser(
        description="Kindle for PCの書籍を自動スクリーンショットでPDF化するツール",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用例:
  python kindle2pdf.py -p 100 -o my_book.pdf
  python kindle2pdf.py -p 50 -o chapter1.pdf -w 5 -i 2.0
  python kindle2pdf.py -p 500 -o book.pdf -a -i 0.8    # 最終ページ自動検知、高速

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
    
    # 出力ファイル名の設定
    if args.output is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = f"kindle_{timestamp}.pdf"
    else:
        output_file = args.output
    
    # 拡張子チェック
    if not output_file.lower().endswith('.pdf'):
        output_file += '.pdf'
    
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
