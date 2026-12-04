from dataclasses import dataclass


@dataclass(frozen=True)
class PhotoOriginal:
    filename: str
    content: bytes


def validate_photo(filename: str, content: bytes) -> PhotoOriginal:
    if not isinstance(content, bytes) or not content:
        raise ValueError('请选择含有原件字节的照片')
    if not isinstance(filename, str):
        raise ValueError('照片来源名须为文字')
    return PhotoOriginal(filename if filename.strip() else '湿样照片', content)
