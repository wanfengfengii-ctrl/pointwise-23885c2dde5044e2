from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class OriginalMark:
    number: str


def validate_marks(numbers: Iterable[str]) -> tuple[OriginalMark, ...]:
    seen: set[str] = set()
    marks: list[OriginalMark] = []
    for number in numbers:
        if not isinstance(number, str) or not number or not all(
            char.isalnum() or char in '_-' for char in number
        ):
            raise ValueError('笔号须由字母、数字、下划线或连字符组成')
        if number in seen:
            raise ValueError(f'重复笔号 {number}')
        seen.add(number)
        marks.append(OriginalMark(number))
    if not marks:
        raise ValueError('至少录入一笔观察')
    return tuple(marks)
