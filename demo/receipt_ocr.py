"""Suggest amounts and billing periods from one photograph of a utility bill."""

import re
import shutil
import subprocess
from datetime import date, timedelta
from decimal import Decimal

from demo.meter_ocr import prepare_ocr_image


_PERIOD = re.compile(r"^\s*(?:(?:расч[её]тный|плат[её]жный)\s+)?период\b|^\s*(?:billing\s+)?period\b", re.I)
_QUANTITY = re.compile(r"^\s*(?:объ[её]м(?:\s+потребления)?|расход|потребление|consumption|quantity)\b", re.I)
_AMOUNTS = (
    ("variable", re.compile(r"^\s*(?:переменное начисление|(?:начислено|сумма) за ресурс|variable charge)\b", re.I)),
    ("total", re.compile(r"^\s*(?:(?:итого\s+)?к оплате|итого|total(?: due)?)\b", re.I)),
    (None, re.compile(r"^\s*(?:сумма(?: начисления)?|начислено|amount)\b", re.I)),
)
_NUMBER = re.compile(r"(?<![\w.,+\-−])(?:[0-9]{1,3}(?: [0-9]{3})+|[0-9]+)(?:[,.][0-9]+)?(?![\w.,])")
_DATE = re.compile(r"(?<!\d)(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{2}\.[0-9]{2}\.[0-9]{4})(?!\d)")
_MONTH = re.compile(r"(?<![.\d])((?:0[1-9]|1[0-2]))[./]([0-9]{4})(?!\d)")
_RUSSIAN_MONTHS = ("январ", "феврал", "март", "апрел", "ма[йя]", "июн", "июл", "август", "сентябр",
                   "октябр", "ноябр", "декабр")
_MONTH_NAME = re.compile(r"\b(" + "|".join(_RUSSIAN_MONTHS) + r")[а-яё]*\s+([0-9]{4})\b", re.I)
_UNIT = re.compile(r"квт\s*[-·•.:]?\s*ч|kwh|гкал|gcal|\b[мm]\s*[3³]\b", re.I)


def _next_month(year, month):
    return date(year + (month == 12), month % 12 + 1, 1)


def _date(value):
    if "." in value:
        day, month, year = map(int, value.split("."))
        return date(year, month, day)
    return date.fromisoformat(value)


def _period(line):
    dates = _DATE.findall(line)
    try:
        if len(dates) == 2:
            start, end = map(_date, dates)
            if not re.search(r"не включ|исключительно|exclusive", line, re.I):
                end += timedelta(days=1)
        elif not dates and (month := _MONTH.search(line)):
            number, year = map(int, month.groups())
            start, end = date(year, number, 1), _next_month(year, number)
        elif not dates and (month := _MONTH_NAME.search(line)):
            number = next(i for i, key in enumerate(_RUSSIAN_MONTHS, 1) if re.fullmatch(key, month[1], re.I))
            year = int(month[2])
            start, end = date(year, number, 1), _next_month(year, number)
        else:
            return None
        if 0 < (end - start).days <= 366:
            return start.isoformat(), end.isoformat()
    except (OverflowError, ValueError):
        return None
    return None


def _decimal(line, places):
    matches = _NUMBER.findall(line)
    if len(matches) == 1:
        raw = matches[0].replace(" ", "").replace(",", ".")
        if re.fullmatch(rf"[0-9]{{1,12}}(?:\.[0-9]{{1,{places}}})?", raw):
            return format(Decimal(raw).normalize(), "f")
    return None


def _unit(line):
    match = _UNIT.search(line)
    if match is not None:
        value = match[0].lower()
        if value.startswith(("к", "k")):
            return "kWh"
        if value.startswith(("г", "g")):
            return "Gcal"
        return "m3"
    return None


def _unique(values):
    return next(iter(values)) if len(values) == 1 else None


def parse_receipt(text):
    periods, quantities = set(), set()
    amounts = {basis: set() for basis, _ in _AMOUNTS}
    for line in text.splitlines():
        line = " ".join(line.split())
        if _PERIOD.match(line) and (period := _period(line)):
            periods.add(period)
        if marker := _QUANTITY.match(line):
            if (quantity := _decimal(line[marker.end():], 6)) is not None:
                quantities.add((quantity, _unit(line[marker.end():])))
        for basis, pattern in _AMOUNTS:
            marker = pattern.match(line)
            if marker:
                if (amount := _decimal(line[marker.end():], 2)) is not None:
                    amounts[basis].add(amount)
                break
    period = _unique(periods)
    quantity = _unique(quantities)
    basis = next((basis for basis, _ in _AMOUNTS if amounts[basis]), None)
    amount = _unique(amounts[basis])
    candidates = {
        "start": period[0] if period else None, "end": period[1] if period else None,
        "quantity": quantity[0] if quantity else None, "unit": quantity[1] if quantity else None,
        "amount_rub": amount, "amount_basis": basis if amount is not None else None,
    }
    missing = [label for key, label in (("start", "период"), ("quantity", "объём"), ("amount_rub", "сумма"))
               if candidates[key] is None]
    return {"candidates": candidates, "missing": missing}


def recognize(encoded):
    executable = shutil.which("tesseract")
    if not executable:
        raise ValueError("OCR недоступен. Введите данные квитанции вручную.")
    image = prepare_ocr_image(encoded, max_side=2600)
    try:
        output = subprocess.run(
            [executable, "stdin", "stdout", "-l", "rus+eng", "--psm", "6"],
            input=image, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12, check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("Не удалось распознать квитанцию. Введите данные вручную.") from error
    return parse_receipt(output.stdout.decode("utf-8"))
