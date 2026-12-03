# 榆湾社区口述展双席领讲服务

策展人用口述档案的具名素材和展程义务登记校样。场务发出东席 `E` 与西席 `W` 的正式单，两席各用本席单上的一个片段。收场员用两份原回件签册，展务负责人和档案员可复核实际片段和逐项出处。

## 本地运行

使用 Python 3.11 标准库，无安装步骤。工作目录为项目根目录。

```sh
python3 -B check_project.py
python3 -B -m unittest discover -s tests -t . -p 'test_*.py'
python3 -B demo.py
```

平台物化时提供 `check_project.py`。演示用临时目录和本机 HTTP，发单及两席接单后关闭发行 HTTP，再分别运行东席选引入、东席选收尾的两场，输出按义务读取的场册出处。`samples/scene.json` 引用同目录的三份固定素材。样例 WAV 是界定素材身份的短音调，讲词见各自 `text`。`speak` 记录讲解员提交的实讲并返回单上原素材。

也可在独立终端手工运行各台。首次在项目目录生成本展密钥，随后各台和重开沿用同一份 32 字节文件。

```sh
python3 -B -c "from pathlib import Path; from secrets import token_bytes; Path('venue.key').open('xb').write(token_bytes(32))"
python3 -B -m app.issuing.desk --db issuing.sqlite3 --key venue.key --port 8101
python3 -B -m app.performance.desk --db east.sqlite3 --seat E --key venue.key --port 8102
python3 -B -m app.performance.desk --db west.sqlite3 --seat W --key venue.key --port 8103
python3 -B -m app.archive.desk --db archive.sqlite3 --issuing-db issuing.sqlite3 --key venue.key --port 8104
```

各台只监听 `127.0.0.1`，启动时打印地址。发行台写发行库，收场台以 SQLite 只读方式访问其中已提交的正式发行记录。两席各写自己的库，收场台写自己的实收和场册库。领讲单及首执的 `proof` 用场内密钥绑定整件内容，搬运时直接转交服务返回的 JSON 对象。各台初始化幂等，已冻结的材料如有变更须登记为新修订。

## HTTP 工作流

POST 使用 `Content-Type: application/json`，请求字段见表。GET 参数均为查询串。业务标识区分大小写，按准确字符串处理，成功响应为 `200`。请求大小上限为 8 MiB。

| 步骤 | 台位与入口 | 参数及结果 |
| --- | --- | --- |
| 1 登记 | 发行 `POST /draft`、`GET /draft` | 登记完整校样，见下文。按 `revision_id` 查询原校样。 |
| 2 冻结 | 发行 `POST /freeze`、`GET /freeze` | `revision_id`，返回整份冻结修订。重复冻结返回原快照。 |
| 3 发单 | 发行 `POST /preview`、`POST /issue`、`GET /ticket` | 预览收 `revision_id` 和可选的 `choices`。发单收 `scene_id`、`revision_id`、`issue_id`，返回场次、修订、发行号和按席位编排的 `tickets`。按 `scene_id`、`seat` 领取单个原件。 |
| 4 实讲 | 本席 `POST /accept`、`GET /held`、`POST /speak`、`POST /retake`、`GET /receipt`、`GET /current` | 接单收 `scene_id` 和原 `ticket`。`/held` 按 `scene_id` 查询。实讲收 `scene_id`、`seat`、`fragment_id`、`request_id`，返回原首执，包含实际片段号、素材和 `receipt_id`。复讲场首讲后 `/retake` 同参复讲一次，返回独立原执并成为当前件。以 `request_id` 查询原首执或复讲原执，`/current` 取本席当前件。 |
| 5 收件 | 收场 `POST /receive`、`GET /received` | 提交 `scene_id` 和未改动的 `receipt`。返回核认的原件与 `qualifications`。按 `scene_id` 查本场已收的原件和资格。复讲场签册以远程当前件核定为准，实收历史不代替本次核定。 |
| 6 封册 | 收场 `POST /seal`、`GET /seal`、`GET /book`、`GET /book/by-seat`、`GET /book/by-obligation` | 封册收 `scene_id`、`request_id`。普通场齐件成功返回 `status=sealed` 与 `book`，缺件返回 `status=pending` 及 `missing_seats`；复讲场远程核对两席当前件，缺首讲、断联或共存待核返回 HTTP `202`、`status=pending` 与 `scene_id`。按 `request_id` 复领封册结果，或按 `book_id` 查询原册和两种出处视图。 |

登记校样字段为 `revision_id`、`obligations`、`fragments`、`choices`。每项义务形如 `{"id":"A","label":"引入"}`。每段片段含 `id`、`text`、`audio`、`qualifications`，其中 `audio` 为非空 PCM WAV 的 Base64，`qualifications` 为可承担的义务号数组。`choices` 为按 `E`、`W` 组织的片段号数组。样例场次中的 `sample` 在提交前展开为相应素材文件里的 `text` 与 `audio`。

发行正式重验冻结校样的两席范围。任意一对候选都须有一对一配法，才可原子发布正式场次、两张单和收场所需的冻结发行记录。预览自带候选时只裁决该输入。输入为空候选、候选引用修订外片段或配法无解时，预览返回 `issuable=false` 和原因。零资格片段不产生任何匹配边。义务和席位使用字符字典序，多解时按升序义务排列席号，选最小元组。相同文本或音频的不同片段仍各有自己的身份。同号片段若同时授权给两席，两席实讲各有自己的首执。

重投同场次、同修订、同发行号复领原票据。每场每席只有一位原执，同席请求号同参重投返回原件。收场台按场次与席位保留首份有效回件，原件重送复用实收。只有两份相容实收齐备后才提交场册、成功封册号及实讲出处。同号待齐后可补件重办。已封场册及两种查询视图只使用封存记录。

## 复讲场

发单 `POST /issue` 在原字段之外接受可选布尔 `retake`（缺省 `false`），该选项随场次固定，同号改动返回 `409`，票据与冻结发行记录都带这一标记。复讲场首讲仍走 `/speak`，每席首讲后可凭本席冻结单上的片段沿 `POST /retake` 复讲一次；复讲生成有独立 `receipt_id` 的新原执并立即成为本席当前件，同段复讲同样产生新原执。`GET /receipt?request_id=…` 可分别查回首讲与复讲两笔，`GET /current?scene_id=…` 返回本席当前件（复讲件优先，否则首讲件）。

复讲场的签册不依赖实收历史：收场台经 HTTP 向两个独立席台核对，先对两席办理停办（`POST /seal-hold`），再各轮询两次 `GET /current`，两轮当前件完全一致才认定该对原执在本次请求窗口内曾共存；随后仍按冻结发行验证原件、用原配法核定义务归属。两席可达、齐件且稳定时办成，册内两席实讲、义务归属及两种出处固定为签册当时的那一对原执，日后复讲不改册。缺首讲、席台不可达或无法核定共存时返回 `202`、`status=pending` 与 `scene_id`，不出新册；同号原参可续办并在办成时解除相关停办，改参返回 `409`。

本展采用的口径是：实际参加签册的席在签册期间暂缓复讲，其 `POST /retake` 返回 `202`，未参加停办的席仍可离线复讲（发行台与收场台都不可达时，凭已装妥的冻结单办理）。回包丢失或服务重开、联络恢复后，同号重投签册可结清办理并解除停办；暂缓的复讲在恢复资格后按原号原参办成，已成功的复讲同号同参复领原执。普通场与旧册流程不变，收场台仍可用 `--east-url`、`--west-url` 指明两席 HTTP 基址，缺省时普通场照常工作。

| 状态 | 业务含义 |
| --- | --- |
| `202` | 复讲场签册因缺首讲、席台不可达或共存待核而暂缓（`status=pending`），或席台在签册停办期间复讲被暂缓；同号原参可续办。 |
| `400` | 输入形状或值错误，例如义务重复、未知义务、重复片段、无效素材。 |
| `404` | 查不到指定修订、正式领讲单、本席记录或成功封册原件。 |
| `409` | 预览外的正式发行拒绝、同号异参、该席已实讲、同席收件冲突、场次已封册、复讲资格不符或齐件后归属不相容。 |
| `422` | 错席、单外片段、凭证内容改动或回件与冻结场次不相容。 |
| `500` | 持久层办理失败。若发单事务写入中断，两席均不出现该次新单。 |

## 回归与出处

`tests/test_issuing.py` 覆盖 v1、v2 和原子发布，手列每对候选并查询两席正式单。`tests/test_performance.py` 覆盖 v3、v4、v5，通过原 HTTP 关停发行台、核对同文异片、重开本席并复领原执。`tests/test_archive.py` 覆盖 v6、v7、v8，核对待齐后同号封册、错场和冲突拒收、东席改选后的西席归属，以及两种送达顺序下的固定归属。封册后登记新修订并重开，复读两种旧册出处。归属断言以手列配法和实讲入口返回的实际原执为依据。
