from collections.abc import Mapping
from dataclasses import dataclass

from layout.layers import LayerOrder, compile_layers
from layout.slots import Slot, normalize_slots


@dataclass(frozen=True)
class SheetSpec:
    title: str
    rows: int
    columns: int
    layers: LayerOrder
    slots: tuple[Slot, ...]


@dataclass(frozen=True)
class IssuedSheet:
    sheet_id: int
    spec: SheetSpec


def build_sheet_spec(payload: object) -> SheetSpec:
    if not isinstance(payload, Mapping):
        raise ValueError('纸样布局须为一个对象')
    title = payload.get('title')
    rows = payload.get('rows')
    columns = payload.get('columns')
    if not isinstance(title, str) or not title.strip():
        raise ValueError('请填写纸样名称')
    for size in (rows, columns):
        if type(size) is not int or not 0 < size < 2**63:
            raise ValueError('纸幅行数和列数须为 SQLite 可保存的正整数')
    order = compile_layers(payload.get('layers'), payload.get('before', []))
    slots = normalize_slots(payload.get('slots'), rows, columns, order.names)
    return SheetSpec(title.strip(), rows, columns, order, slots)
