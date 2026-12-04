from dataclasses import dataclass
from heapq import heapify, heappop, heappush


@dataclass(frozen=True)
class LayerOrder:
    names: tuple[str, ...]


def compile_layers(names: object, before: object) -> LayerOrder:
    if not isinstance(names, (list, tuple)) or not names:
        raise ValueError('至少声明一层材料')
    if not isinstance(before, (list, tuple)):
        raise ValueError('材料先后约束须为列表')
    indexes: dict[str, int] = {}
    for index, name in enumerate(names):
        if not isinstance(name, str) or not name or name.strip() != name:
            raise ValueError('材料名须为非空文字且首尾无空白')
        if name in indexes:
            raise ValueError(f'重复材料 {name}')
        indexes[name] = index

    successors: list[set[int]] = [set() for _ in names]
    incoming = [0 for _ in names]
    for pair in before:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError('每条材料先后约束须由两个材料名组成')
        early, late = pair
        if not all(isinstance(name, str) and name in indexes for name in pair):
            raise ValueError('材料先后约束引用了未声明的材料')
        start, end = indexes[early], indexes[late]
        if end not in successors[start]:
            successors[start].add(end)
            incoming[end] += 1

    ready = [index for index, count in enumerate(incoming) if count == 0]
    heapify(ready)
    ordered: list[str] = []
    while ready:
        index = heappop(ready)
        ordered.append(names[index])
        for successor in successors[index]:
            incoming[successor] -= 1
            if incoming[successor] == 0:
                heappush(ready, successor)
    if len(ordered) != len(names):
        raise ValueError('材料先后约束存在环')
    return LayerOrder(tuple(ordered))
