# 社区修复画室试色交样台

领课人定版纸样，学员交湿样原照，助教在纸样旁补辨位标，修复师按固定册号查实绩和原件。照片内可先确定的笔迹可以先入册，仍有歧义的笔迹留在原收件。

## 运行

使用 Python 3.11，无需额外依赖。命令在项目根目录执行。数据库路径所在目录须可写。工作台默认只监听 `127.0.0.1`。

```sh
python3 -B -m workbench.application --database workspace.sqlite3 --port 8000
```

在浏览器打开 `http://127.0.0.1:8000/`。将 `samples/sheet.json` 的内容填入签单表单。可以上传自己的照片，或将样例解码成文件后在浏览器选择。

```sh
python3 -B -c "import base64; from pathlib import Path; Path('wet-a.png').write_bytes(base64.b64decode(Path('samples/wet-a.b64').read_text()))"
```

交样表单逐行输入 `X=A,B`、`Y=A,B`、`Z=C`。在收件页可见 Z 已归 C，X 和 Y 待辨。先从单页封册，册中只有 Z。将收件页打开两次，先办 X→B，再用另一张打开的旧页提交 Y→B。第二次提交会在原收件页显示冲突和当前结果。回到单页封新册，按 Y、Z、X 排列。停服并用同一数据库启动后，两册均可按原号领取。

```sh
python3 -B check_project.py
python3 -B -m unittest -v tests.test_finish.FinishTests.test_frozen_book_reload
```

控制台物化时提供 `check_project.py`，它运行原完整回归。演示使用固定纸样、合成 PNG 和临时数据库，经过实际 HTTP 和 SQLite，输出经断言的场景结果。`samples/cases.json` 存放固定的逐笔输入。单独使用源码时也可运行 `python3 -B -m unittest discover -s tests -t . -v`。

## HTTP 接口

| 请求 | 输入与成功响应 |
| --- | --- |
| `GET /` 或 `GET /sheets/new` | 签单页 |
| `POST /sheets` | JSON 布局，或 URL 编码的 `layout` 字段内放同一 JSON。303 跳转到新试色单 |
| `GET /sheets/{id}` | 定版格位、材料序、交样及封册表单 |
| `POST /sheets/{id}/photos` | `multipart/form-data`，文件字段 `photo`、UTF-8 文本字段 `observations`。201、原收件的 `Location` 和逐笔结果页 |
| `GET /receipts/{id}` | 原件出处、已归位及待辨笔迹，待辨行带补辨表单 |
| `GET /receipts/{id}/photo` | 原照片字节，下载响应 |
| `POST /receipts/{id}/confirm` | URL 编码的 `mark`、`slot`、`token`。200 显示首次办理结果和当前收件，或 409 显示冲突和当前收件 |
| `POST /sheets/{id}/books` | 封出固定册，303 跳转到册页 |
| `GET /books/{id}` | 按冻结顺序展示册内条目、出处和首执 |

未知对象返回 404，输入不合法或没有可收入的试色返回 422。请求体上限 12 MiB，超限返回 413。上传保存实际字节，文件名用于显示，工作台以下载方式返回原件。每次有效交样产生独立收件，同名文件仍可独立领取。

布局字段为 `title`、`rows`、`columns`、`layers`、`before` 和 `slots`。`before` 的每对材料按早、晚填写。格位字段为 `name`、`row`、`column`、`layer`。行列从左上原点按整数格计数。格名、笔号使用字母、数字、下划线或连字符。行、列从 0 起，同一格名或行列组合只能写一次。材料和格位引用按原单识别。观察用一行一笔、等号右侧逗号分隔候选，重复候选按第一次出现保留。

## 洁净对照办理

洁净对照接口的完整契约以 `CLEAN.md` 为准。先启动独立接触台（各自落库 `contacts.sqlite3`），
再用 `--contact-url` 启动编册台（即本工作台，库仍是 `workspace.sqlite3`）：

```sh
python3 -B -m contact_station.port --database contacts.sqlite3 --port 8001
python3 -B -m workbench.application --database workspace.sqlite3 --host 127.0.0.1 --port 8000 --contact-url http://127.0.0.1:8001
```

从原收件页的「洁净核对」入口（`GET /receipts/{id}/clean`）开启一轮：轮内名单是开启时
已归位首执的快照，另有一枚起初沾色的刮片 `tool`。转触登记在接触台
`POST /contacts/{receipt_id}`（`request_id`、`donor`、`recipient`），实办返回
`contact_id` 与按实办顺序编号的 `seq`；沾色按实触当时的供方状态传播、受方沾色后保留。
编册台 `POST /receipts/{id}/cleanbooks` 凭请求号与非空首执名单签册：全部洁净才出
洁净册（`GET /cleanbooks/{book_id}`，`Accept: application/json` 读回 `book_id`、
`receipt_id`、`first_ids`、`cutoff`、`photo_url`）；沾色返回 409 与按失格首执号
列出的实执链；接触台断联失答未核清返回 202，同号同参重投续办；同号改参或串收件
返回 409，未知收件或册号 404，格式错 422。已出洁净册冻结名单与接触截点，后续沾色
不改旧册；普通封册与旧册地址保持不变。

```sh
python3 -B check_project.py
python3 -B clean_fixture.py
python3 -B -m unittest -v tests.test_clean
```

## 状态和计算

- `layout` 持有定版单。定版层序满足材料先后关系，多个可排材料按声明顺序选择。重复格名、重复实格、越界、未知材料和层序环在定版前拒绝。
- `intake` 持有原件及原观察。有效交样和本次新增首执共同提交。原观察可按收件和笔号复查。
- `placement` 持有首执和成功办理记录。对一张照片枚举完整的一对一归属，逐笔统计实际可达格位。无解拒收，可达位唯一则发首执，多解则展示真正可选格位。补辨在写事务中按当前组裁决，连带落位和首次办理结果一起保存。每张收件下的网页按笔使用稳定的原确认标识，接口调用者也可提供自己的标识。同标识同笔同位复领首次结果，同标识异参冲突。已归位的笔首次以新标识确认原位时可成功并返回空新增。
- `samplebook` 按定版层序、格位行列、收件号及笔号稳定排序。每条使用一笔首执，与原照片、原笔和格位关联。封册保存实际序次和出版层序，后来补辨可用于新册。照片内排他与不同照片提供同格试色可以同时成立。
- `workbench` 把纸样、原收件、确认结果和固定册绑定到独立的页面地址。新工作台连接会保留原数据库中的用户记录。纸样改动以新单表达，原收件与原册继续引用以前定版。

Python 调用入口分别为 `layout.issue.issue_sheet`、`workbench.sheet_page.view_sheet`、`intake.receipts.submit_photo`、`workbench.receipt_page.view_receipt`、`placement.confirmations.confirm_mark`、`samplebook.seal.seal_book` 和 `samplebook.read.read_book`。可先调用 `workbench.application.init_workspace`，用 `connect_workspace` 连接同库。写入口拥有自己的事务，调用时连接应处于空闲状态。未知对象抛 `KeyError`，无效业务输入抛 `ValueError`，确认冲突以 `ConfirmationOutcome` 返回当前逐笔结果。
