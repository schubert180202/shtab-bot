"""Фильтр ников с матом и оскорблениями.

Ловит корни слов, в том числе через латиницу, цифры и разделители
(«x_y_й», «cyk@»). Список можно дополнять: корень пишется маленькими буквами.
Сомнительные ники всё равно смотрит штаб, когда подтверждает заявку.
"""
import re
import unicodedata

CYR_ROOTS = [
    "хуй", "хуе", "хуя", "хуи", "хули", "пизд", "ебат", "ебан", "ебал", "еблан", "ебуч", "ебн",
    "уеб", "выеб", "заеб", "разъеб", "разеб", "долбоеб", "бляд", "блят", "сука", "суки", "сучк",
    "сучар", "мудак", "мудил", "пидор", "пидар", "педик", "залуп", "шлюх", "гандон", "гондон",
    "дроч", "дебил", "порн", "секс", "гитлер", "нацист",
]
LAT_ROOTS = [
    "fuck", "fuk", "shit", "bitch", "cunt", "nigg", "faggot", "whore", "porn", "sex", "hitler",
    "nazi", "khui", "hui", "huy", "pizd", "blyad", "blyat", "suka", "pidor", "pidar", "ebat",
]

# латинские и цифровые двойники → кириллица
_TO_CYR = str.maketrans({
    "a": "а", "b": "в", "c": "с", "e": "е", "k": "к", "m": "м", "h": "н", "o": "о", "p": "р",
    "t": "т", "x": "х", "y": "у", "u": "и", "3": "з", "0": "о", "6": "б", "4": "ч", "@": "а",
    "ё": "е",
})
_TO_LAT = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "@": "a", "$": "s", "!": "i"})


def _letters(s: str) -> str:
    return re.sub(r"[^a-zа-яё0-9@$!]", "", s)


def contains_bad_word(text: str) -> bool:
    s = unicodedata.normalize("NFKC", text).lower()
    s = _letters(s)
    cyr = s.translate(_TO_CYR)
    lat = s.translate(_TO_LAT)
    return any(r in cyr for r in CYR_ROOTS) or any(r in lat for r in LAT_ROOTS)
