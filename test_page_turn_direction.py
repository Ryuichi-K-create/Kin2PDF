#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ページ送り方向の回帰テスト。"""

from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch

from kindle2pdf import Kindle2PDF, build_parser


class PageTurnDirectionTest(TestCase):
    def make_converter(self, direction: str = "right") -> Kindle2PDF:
        converter = Kindle2PDF.__new__(Kindle2PDF)
        converter.page_turn_direction = direction
        converter.page_interval = 1.0
        return converter

    @patch("kindle2pdf.pyautogui.press")
    def test_default_direction_uses_right_arrow(self, press) -> None:
        converter = self.make_converter()
        converter.wait_interruptibly = lambda _seconds: True

        self.assertTrue(converter.next_page())

        press.assert_called_once_with("right")

    @patch("kindle2pdf.pyautogui.press")
    def test_reversed_direction_uses_left_arrow(self, press) -> None:
        converter = self.make_converter("left")
        converter.wait_interruptibly = lambda _seconds: True

        self.assertTrue(converter.next_page())

        press.assert_called_once_with("left")

    def test_cli_reverse_option_is_opt_in(self) -> None:
        parser = build_parser()

        normal = parser.parse_args(["--pages", "1"])
        reversed_turn = parser.parse_args(["--pages", "1", "--reverse-page-turn"])

        self.assertFalse(normal.reverse_page_turn)
        self.assertTrue(reversed_turn.reverse_page_turn)

    def test_invalid_direction_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "ページ送り方向"):
            Kindle2PDF(1, Path("book.pdf"), page_turn_direction="up")


if __name__ == "__main__":
    main()
