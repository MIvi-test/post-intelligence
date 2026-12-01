"""Validate and normalize a photo attached to an operations completion."""

import base64
import binascii
from io import BytesIO

from PIL import Image, ImageOps


MAX_PHOTO_BYTES = 4 * 1024 * 1024
MAX_PHOTO_PIXELS = 16_000_000
COMPLETION_CHECKLIST = (
    ("task_done", "Работа выполнена по заданию"),
    ("result_checked", "Результат проверен на месте"),
)


def completion_checklist():
    return [{"id": key, "label": label} for key, label in COMPLETION_CHECKLIST]


def prepare_completion(payload):
    checked = payload["checked"]
    keys = {key for key, _ in COMPLETION_CHECKLIST}
    if (not isinstance(checked, list) or len(checked) != len(keys)
            or any(not isinstance(item, str) for item in checked) or set(checked) != keys):
        raise ValueError("Отметьте все пункты чек-листа.")
    comment = payload["note"]
    if not isinstance(comment, str) or not 1 <= len(comment.strip()) <= 400:
        raise ValueError("Введите комментарий длиной от 1 до 400 символов.")
    return completion_checklist(), comment.strip(), normalize_photo(payload["photo_base64"])


def normalize_photo(encoded):
    if not isinstance(encoded, str) or not 0 < len(encoded) <= (MAX_PHOTO_BYTES + 2) // 3 * 4:
        raise ValueError("Выберите фото JPEG или PNG размером до 4 МБ.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("Не удалось прочитать фото.") from error
    if not 0 < len(data) <= MAX_PHOTO_BYTES:
        raise ValueError("Выберите фото JPEG или PNG размером до 4 МБ.")
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as image:
            if image.width * image.height > MAX_PHOTO_PIXELS or getattr(image, "n_frames", 1) != 1:
                raise ValueError("Пришлите один кадр до 16 Мп.")
            pixels = ImageOps.exif_transpose(image).convert("RGB")
        pixels.thumbnail((1600, 1600))
        output = BytesIO()
        pixels.save(output, format="JPEG", quality=85)
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("Не удалось прочитать изображение JPEG или PNG.") from error
    return output.getvalue()
