"""转触对象解析与按实办顺序重放的沾色传播。"""
from collections.abc import Iterable
from dataclasses import dataclass

from clean import TOOL


@dataclass(frozen=True)
class PropagationStep:
    """一笔已实办转触的最小重放视图。"""

    seq: int
    contact_id: int
    donor: str
    recipient: str


def canonical_object(value: object) -> str:
    """把接口中的供/受方规范化为落库标签。

    合法值只有字符串 ``"tool"`` 或正整数首执号（JSON 数字，布尔不算整数）。
    落库与重放统一使用标签：``"tool"`` 或首执号的十进制字符串。
    """
    if value == TOOL and isinstance(value, str):
        return TOOL
    if type(value) is int and not isinstance(value, bool) and value > 0:
        return str(value)
    raise ValueError('供方和受方须为本轮首执正整数或字符串 "tool"')


def wire_object(label: str) -> object:
    """把落库标签转回接口线上值：首执号为整数，刮片为 ``"tool"``。"""
    if label == TOOL:
        return TOOL
    return int(label)


def form_object(value: object) -> str:
    """解析网页表单里的供/受方（表单值一律是字符串）。"""
    if value == TOOL:
        return TOOL
    if isinstance(value, str) and value.isdigit() and not value.startswith('0'):
        return canonical_object(int(value))
    raise ValueError('供方和受方须选择刮片或本轮首执')


def normalize_request_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError('request_id 须为非空字符串')
    return value


def normalize_first_ids(value: object) -> tuple[int, ...]:
    """校验签册名单：本轮不同首执正整数的非空数组。

    JSON 调用给整数；网页表单给十进制字符串，这里一并接受并归一为整数。
    重复、空名单、非正整数、布尔均按格式错误处理。
    """
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError('签册名单须为非空的首执正整数数组')
    ids: list[int] = []
    for item in value:
        if type(item) is int and not isinstance(item, bool):
            first_id = item
        elif isinstance(item, str) and item.isdigit() and not item.startswith('0'):
            first_id = int(item)
        else:
            raise ValueError('名单中的首执号须为正整数')
        if first_id <= 0:
            raise ValueError('名单中的首执号须为正整数')
        if first_id in ids:
            raise ValueError('签册名单不得包含重复首执')
        ids.append(first_id)
    return tuple(ids)


def parse_contact_payload(payload: object) -> tuple[str, str, str]:
    """解析并校验 ``POST /contacts/{id}`` 的 JSON 体，返回 (请求号, 供方标签, 受方标签)。"""
    if not isinstance(payload, dict):
        raise ValueError('转触请求须为 JSON 对象')
    request_id = normalize_request_id(payload.get('request_id'))
    donor = canonical_object(payload.get('donor'))
    recipient = canonical_object(payload.get('recipient'))
    if donor == recipient:
        raise ValueError('供方与受方须为不同对象')
    return request_id, donor, recipient


def steps_from_records(records: Iterable[dict]) -> tuple[PropagationStep, ...]:
    """从接触台 GET /contacts 的实办记录构造按 seq 排序的重放步骤。"""
    steps: list[PropagationStep] = []
    for record in records:
        if record.get('status', 'applied') != 'applied':
            continue
        seq = record.get('seq')
        contact_id = record.get('contact_id')
        if type(seq) is not int or type(contact_id) is not int:
            continue
        steps.append(PropagationStep(
            seq=seq,
            contact_id=contact_id,
            donor=canonical_object(record.get('donor')),
            recipient=canonical_object(record.get('recipient')),
        ))
    return tuple(sorted(steps, key=lambda step: step.seq))


def replay_taint(steps: Iterable[PropagationStep]) -> dict[int, list[int]]:
    """按实办顺序重放沾色传播。

    刮片起初沾色，传播链为空（源头）。每笔实触只把供方在当时已有的沾色
    传给尚未沾色的受方；受方一旦沾色，其传播链即固定保留。返回每个被沾色
    首执号对应的 ``contact_id`` 传播链（按传播顺序排列）。
    """
    chain_of: dict[str, tuple[int, ...]] = {TOOL: ()}
    for step in sorted(steps, key=lambda item: item.seq):
        donor_chain = chain_of.get(step.donor)
        if donor_chain is None:
            # 供方在该实触时刻尚未沾色（例如倒序实办中先发生的 X→Y）。
            continue
        if step.recipient not in chain_of:
            chain_of[step.recipient] = donor_chain + (step.contact_id,)
    return {
        int(label): list(chain)
        for label, chain in chain_of.items()
        if label != TOOL
    }


def tainted_chains(first_ids: Iterable[int], taint: dict[int, list[int]]) -> dict[str, list[int]]:
    """取所选名单中失格首执的实执链，键为字符串首执号。"""
    return {str(first_id): taint[first_id] for first_id in first_ids if first_id in taint}
