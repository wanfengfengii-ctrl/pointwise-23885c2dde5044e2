from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Slot:
    name: str
    row: int
    column: int
    layer: str


def normalize_slots(
    raw: object, rows: int, columns: int, layers: Sequence[str]
) -> tuple[Slot, ...]:
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ValueError('至少声明一个试色位')
    names: set[str] = set()
    coordinates: set[tuple[int, int]] = set()
    slots: list[Slot] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise ValueError('每个试色位须提供格名、行、列和材料层')
        name = item.get('name')
        row = item.get('row')
        column = item.get('column')
        layer = item.get('layer')
        if not isinstance(name, str) or not name or not all(
            char.isalnum() or char in '_-' for char in name
        ):
            raise ValueError('格名须由字母、数字、下划线或连字符组成')
        if type(row) is not int or type(column) is not int:
            raise ValueError(f'试色位 {name} 的行列须为整数')
        if not (0 <= row < rows and 0 <= column < columns):
            raise ValueError(f'试色位 {name} 超出纸幅')
        if not isinstance(layer, str) or layer not in layers:
            raise ValueError(f'试色位 {name} 引用未声明的材料')
        if name in names:
            raise ValueError(f'重复格名 {name}')
        if (row, column) in coordinates:
            raise ValueError(f'试色位 {name} 与另一位标使用同一实格')
        names.add(name)
        coordinates.add((row, column))
        slots.append(Slot(name, row, column, layer))
    return tuple(slots)
