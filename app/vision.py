"""Chuẩn bị ảnh cho model, không thay ảnh gốc trong thư viện."""
from io import BytesIO
import warnings
from PIL import Image, ImageOps, UnidentifiedImageError
from .providers.base import ProviderError

MAX_IMAGE_BYTES = 30 * 1024 * 1024
MAX_PIXELS = 60_000_000


def open_image(data):
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ProviderError('Ảnh trống hoặc lớn hơn 30 MB.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            image = Image.open(BytesIO(data))
            if image.width * image.height > MAX_PIXELS:
                raise ProviderError('Ảnh vượt quá 60 triệu điểm ảnh.')
            image.load()
            return ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ProviderError('Không đọc được ảnh; hãy dùng PNG, JPG hoặc WebP hợp lệ.') from error


def prepare_image(data):
    return prepare_pil(open_image(data))


def prepare_pil(image):
    image = image.convert('RGB')
    image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    output = BytesIO()
    image.save(output, format='JPEG', quality=92)
    return output.getvalue(), 'image/jpeg'


def storage_image(data):
    """Kiểm tra ảnh; giữ byte và EXIF gốc của các định dạng trình đọc hỗ trợ."""
    image = open_image(data)
    with Image.open(BytesIO(data)) as source:
        ext = {'JPEG':'jpg', 'PNG':'png', 'WEBP':'webp'}.get(source.format)
    if ext:
        return data, ext, image.width, image.height
    output = BytesIO()
    try:
        image.save(output, format='WEBP', quality=90)
        ext = 'webp'
    except (OSError, ValueError):
        output = BytesIO()
        image.convert('RGB').save(output, format='JPEG', quality=92)
        ext = 'jpg'
    return output.getvalue(), ext, image.width, image.height
