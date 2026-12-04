"""洁净对照办理：轮次、转触沾色传播与洁净册。

业务规则见 CLEAN.md 与原题说明：

* 每收件开一轮，轮内对象为开启时已归位的首执（快照）与一枚起初沾色的刮片 ``tool``。
* 转触按实办顺序落 ``seq``；沾色只在实触当时由供方传给受方，受方一旦沾色便保留。
* 签册依据是签册处理时接触台已实办的前缀，``cutoff`` 为最后一个实办序号。
* 已出洁净册冻结名单、截点与接触前缀，后续沾色不改已出册。
"""

TOOL = 'tool'
MAX_BODY_BYTES = 12 * 1024 * 1024
CONTACT_TIMEOUT = 8.0


class CleanConflict(Exception):
    """同号改参、串收件、轮次缺失等业务状态冲突（HTTP 409）。"""


class ContactUnavailable(Exception):
    """编册台无法从接触台核清转触记录（HTTP 202 待核的触发条件）。"""
