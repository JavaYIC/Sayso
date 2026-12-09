"""Normalize the Chinese portions of generated text before displaying or inserting it."""

from functools import cache
from pathlib import Path
import re

import opencc


SIMPLIFIED_CHINESE_PROMPT = "输出中的中文一律使用简体字。保留其他语言、标点和原有格式。"
_KANA_AND_HANGUL = "\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f\u1100-\u11ff\u3130-\u318f\uac00-\ud7ff"
_HAN = "\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af"
_EAST_ASIAN_RUN = re.compile(f"[{_HAN}{_KANA_AND_HANGUL}]+")
_KANA_OR_HANGUL = re.compile(f"[{_KANA_AND_HANGUL}]")


@cache
def _converter():
    config = Path(opencc.__file__).parent / "clib" / "share" / "opencc" / "t2s.json"
    return opencc.OpenCC(str(config))


def simplified_chinese(text):
    def convert(match):
        run = match[0]
        # Kana and Hangul mark runs that can contain Japanese or Korean Han characters.
        return run if _KANA_OR_HANGUL.search(run) else _converter().convert(run)

    return _EAST_ASIAN_RUN.sub(convert, text)
