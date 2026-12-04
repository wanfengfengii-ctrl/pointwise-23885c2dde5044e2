# 洁净对照办理接口

## 网页与启动

从原收件页开启该收件的洁净核对。每张收件可开一轮，轮内对象为开启时已归位的原笔及一枚刮片。重复开启可回到原有这一轮。网页提供转触登记、办理状态、原笔选择和洁净册读取。修复师在册页可下载原照，核对入册首执和接触截点。接触台可在编册台断开时单独办理转触。

基线接触台可用第一条命令启动并访问 `GET /healthz`。完成洁净办理后，用第二条命令连接两端。用原数据库路径重启可继续办理。普通工作台可按 README 的方式启动。

```sh
python3 -B -m contact_station.port --database contacts.sqlite3 --port 8001
python3 -B -m workbench.application --database workspace.sqlite3 --host 127.0.0.1 --port 8000 --contact-url http://127.0.0.1:8001
```

## 办理请求

以下 POST 的接口调用使用 `Content-Type: application/json`。网页表单和接口请求适用相同办理规则。路径中的编号是十进制正整数。`request_id` 是非空字符串，转触与签册各使用自己的请求号。每类请求中，同号同参可继续办理或取原结果，同号改参或串收件为 409。400 类业务错误的正文包含可读原因。

| 受理端 | 请求 | 输入与响应 |
| --- | --- | --- |
| 编册台 | `POST /receipts/{receipt_id}/clean` | 提交 `{}`。办理成功返回 201 或 200，含 `receipt_id` 和本轮的 `first_ids`。 |
| 接触台 | `POST /contacts/{receipt_id}` | 提交 `request_id`、`donor`、`recipient`。供、受方分别用本轮的首执正整数或字符串 `"tool"` 表示，双方须为不同对象。实办返回 201 或 200，含 `status: "applied"`、`request_id`、`donor`、`recipient`、`contact_id` 和 `seq`。暂候返回 202，含 `status: "pending"`、`request_id` 和 `reason`。 |
| 接触台 | `GET /contacts/{receipt_id}` | 200 返回 `receipt_id` 及 `contacts` 数组。实办记录按 `seq` 递增，暂候项含双方、请求号和原因。 |
| 编册台 | `POST /receipts/{receipt_id}/cleanbooks` | 提交 `request_id` 和 `first_ids`。名单为本轮不同首执正整数的非空数组，同一名单以所选首执判断。签出返回 201 或 200，含 `status: "issued"`、`request_id`、`book_id`、`receipt_id`、`first_ids` 和 `cutoff`。待核返回 202，含 `status: "pending"`、`request_id` 和 `reason`。因沾色拒签时返回 409，含 `status: "tainted"`、`request_id` 和 `chains`。 |
| 编册台 | `GET /cleanbooks/{book_id}` | 200 显示洁净册。发送 `Accept: application/json` 时读回 `book_id`、`receipt_id`、`first_ids`、`cutoff` 和 `photo_url`。 |

`contact_id` 可在同收件的转触记录中查回。`seq` 按实际办成顺序从 1 编号。`cutoff` 是签册所据的最后一个实办序号，空前缀用 0 表示。`chains` 按每枚失格首执号列出从刮片到该原笔的实际传播执号，按传播顺序排列。`photo_url` 指向原收件照片下载地址。

未知收件或册号返回 404，格式不合约定返回 422。引用本轮名单以外的首执返回 409。202 说明结果暂候或待核，同参重投可以继续查办。实办序号只对应已经发生的转触。结果一经签出或拒签，同参重投返回原业务结果。普通册仍使用原网页和原地址。

## 办理演练

用 `samples/sheet.json` 定版，上传 `samples/wet-a.b64` 解码后的照片，观察填写 `samples/cases.json` 中的 `chain`。该收件页显示 X 在 A、Y 在 B、Z 在 C，从该页取各笔首执。

- 实办刮片→X、X→Y，申请只签 Y。应收到 409，链中能查到这两笔实执。选 Z 应可签出。用新收件交换两笔实办顺序，Y 可签出，X 仍因沾色拒签。
- X 已沾色，申请签 Y。交错提交 X→Y 和 X→Z，X→Z 可以实办。若 X→Y 已在签册依据成立前实办，签 Y 应拒绝。若签册依据先成立，后续 X→Y 应保留原册及原截点，新申请仍须按当时的沾色情况办理。
- 分别演练请求未到达和原签册已成立但回包丢失。失答未查清时观察待核。恢复连接并用原库重开两端，以原号原参续办，再读回已成立的册号、名单与截点。换参或串收件时查看冲突，回到原册及普通册查看原照和首执。

`clean_fixture.py` 中的 `HttpRelay` 可经真实 HTTP 转发请求。`ExchangeGate` 可以在指定请求向上游转发前或完整回包后暂停，也可以丢弃该次交换。先用基线夹具里的旧签单场景核对暂停及丢回包，再用洁净办理请求重演上面的事件。

```sh
python3 -B check_project.py
python3 -B clean_fixture.py
```
