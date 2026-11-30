"""Read a cropped meter register without storing the input image."""

import base64
import binascii
import csv
import re
import shutil
import subprocess
from io import BytesIO, StringIO

from PIL import Image, ImageOps


MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_PIXELS = 16_000_000
_READING = re.compile(r"[0-9]{1,15}(?:[.,][0-9]{1,6})?")


def prepare_ocr_image(encoded, *, max_side=2000):
    if not isinstance(encoded, str) or not 0 < len(encoded) <= (MAX_IMAGE_BYTES + 2) // 3 * 4:
        raise ValueError("Выберите фото JPEG или PNG размером до 4 МБ.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("Не удалось прочитать фото.") from error
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Фото должно быть не больше 4 МБ.")
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as image:
            if image.width * image.height > MAX_PIXELS or getattr(image, "n_frames", 1) != 1:
                raise ValueError("Пришлите один кадр до 16 Мп.")
            pixels = ImageOps.exif_transpose(image).convert("L")
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("Не удалось прочитать изображение JPEG или PNG.") from error
    pixels.thumbnail((max_side, max_side))
    output = BytesIO()
    ImageOps.autocontrast(pixels).save(output, format="PNG")
    return output.getvalue()


def recognize(encoded):
    executable = shutil.which("tesseract")
    if not executable:
        raise ValueError("OCR недоступен. Укажите показание вручную.")
    png = prepare_ocr_image(encoded)
    try:
        result = subprocess.run(
            [executable, "stdin", "stdout", "-l", "eng", "--psm", "7",
             "-c", "tessedit_char_whitelist=0123456789.,", "tsv"],
            input=png, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("Не удалось распознать фото. Обрежьте его до строки показания или введите число вручную.") from error
    seen = {}
    for row in csv.DictReader(StringIO(result.stdout.decode("utf-8")), delimiter="\t"):
        raw = row.get("text") or ""
        if row.get("level") == "5" and _READING.fullmatch(raw):
            value = raw.replace(",", ".")
            confidence = max(0, min(100, round(float(row["conf"]))))
            seen[value] = max(seen.get(value, 0), confidence)
    return [{"value": value, "confidence": score}
            for value, score in sorted(seen.items(), key=lambda item: -item[1])[:5]]
