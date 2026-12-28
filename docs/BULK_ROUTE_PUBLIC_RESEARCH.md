# 企业微信合并转发记录：批量导出路线核查

核查日期：2026-12-13。目标客户端：Windows 企业微信 5.0.13.6012。本文只研究公开资料、官方文档和项目自己的开源源码；未下载或运行第三方软件，未读取本地私人聊天、数据库、密钥或缓存，未向外部查询提交私人正文。现场证据由主任务提供，单独标注，本文不包含聊天正文。

## 结论与顺序

1. **首选：复制原会话中的整张合并记录卡片，读取系统剪贴板的 `WeWork Message` 对象，在本机解析。** 初始现场反馈证明首末屏正文均在对象中；后续本机实验已解析 100 条完整源节点，并用第二份样本验证 31 条外层记录和 5 条嵌套子消息。已分别完成解析落盘和资源核验，详见 [本机验证报告](BULK_ROUTE_LOCAL_VALIDATION.md)。不能据此承诺所有版本或所有卡片都完整，也不能把缓存预览当原图。
2. **原生多选是可短测的备选。** 第一方版本记录确实提到批量选择一段消息，但没有证据证明当前 Windows 合并详情窗口支持同样操作，更没有证据证明“多选”必然产生完整可读导出。
3. **官方会话内容存档是企业侧授权接口，不是读取任意已打开卡片的接口。** 对已存在于授权存档流中的 `chatrecord` 可以批量获取；不应为本次旧记录导出临时开通并假设能回溯。当前旧版 C SDK 文档写的是近 **5 天**，不是网上常见的 3 天。
4. **没有核查到满足全部条件的成熟现成开源工具。** 一些真实支持企业微信的工具依赖数据库解密或进程内存补丁；个人微信工具的“合并记录支持”不能直接用于企业微信。

以上优先级是结合当前样本证据作出的工程判断，不是官方保证。逐条鼠标复制不应继续作为主路线。

## Evidence 标记

- **E1 — 官方资料**：腾讯官方开发文档、帮助中心或腾讯发布的版本记录。
- **E2 — 项目原始资料**：被评估项目自己的源码、README、能力说明；只证明该项目的实现和声明，不代替腾讯接口契约。
- **E3 — 现场证据**：主任务在用户已授权本地环境取得的观察；本研究未独立重复读取私人数据。
- **E4 — 规范与推断**：Windows、Boost、Protobuf 的官方规范，以及明确标出的工程推断。
- **未证实**：未得到足以支持该结论的原始证据；不以搜索结果缺失推断产品绝对不支持。

## 1. 整卡剪贴板：当前最有把握的路线

### 已经证明的内容

**Evidence：E3，主任务现场反馈。**

- 复制对象是原会话里的一整张合并转发卡片，而非详情窗口里逐条消息。
- `WeWork Message` 对象大小为 62,260 字节，含 Boost archive 文本头，后接约 62,216 字节的二进制载荷。
- 此前真实逐条导出的 83 条原生正文全部能在该对象中逐字找到；首屏、末屏均覆盖。
- 此前单条复制还观察到 `CF_UNICODETEXT`、`CF_HDROP`，但这些格式不能单独证明完整合并记录的结构。

**适用条件：** 当前样本、当前客户端版本、用户有权查看并使用原生“复制”的卡片。嵌套卡片、超大记录、分段下载记录、过期附件及其他版本仍待验证。

### 公开规范能支持什么

**Evidence：E4。** Windows 同一剪贴板对象可以同时提供多个表示格式；应用可以注册自己的格式。因此纯文本只显示卡片摘要时，不能据此认定专有对象也只有摘要。读取时应枚举格式并按名称识别，不固定会话中的动态格式编号。[Microsoft：Clipboard Formats](https://learn.microsoft.com/en-us/windows/win32/dataxchg/clipboard-formats)

**Evidence：E4。** Boost 官方源码定义 archive 签名 `serialization::archive`，并区分库格式版本；这个头支持“序列化封装”的判断，但不能单独证明后续业务结构。[Boost：basic_archive.cpp](https://github.com/boostorg/serialization/blob/develop/src/basic_archive.cpp)

**Evidence：E4。** Protobuf 的 wire format 使用字段号、wire type、varint 和带长度的字段。仅凭 wire type 2 无法区分字符串、bytes 和嵌套消息；没有 `.proto` 时仍可做有边界的结构读取，但字段语义须用样本核验。解析是对用户主动复制到系统剪贴板的数据做反序列化，不需要数据库密钥或客户端注入。[Protocol Buffers：Encoding](https://protobuf.dev/programming-guides/encoding/)

### 建议验收方式

**Evidence：E3 + E4，工程建议，尚非全部实测结果。**

1. 只消费用户当前复制的专有对象，先校验封装、长度、最大对象大小；不监控其他来源的全局剪贴板。
2. 用独立的本地解析器逐层识别 protobuf 字段。保留消息顺序、原始正文、消息类型、时间和发言人；不把所有可打印字符串拼成“聊天记录”。
3. 把正文命中核验升级为逐条结构核验：83 条已知正文均应映射到消息节点，同时排查重复文本、引用文本和遗漏节点。最后一条、跨屏内容、长文本和重复正文都应检查。
4. 图片、文件和嵌套记录独立统计：有标识不代表文件已导出，有缓存路径不代表资源完整。缺失资源明确标为缺失，不能安静丢弃。
5. 用合成数据建立回归样本；私人载荷、正文和凭据不进公开仓库、工具日志或外部问题帖。

**公开证据限制：** 本轮没有找到可确认适用于 Windows 企业微信 5.0.13.6012 的官方 `WeWork Message` `.proto` 或成熟开源解析器。不得把官方存档的 JSON `chatrecord` 模型当作剪贴板 protobuf 字段定义。现有样本足以证明应继续解析整卡，不足以保证任何合并记录都包含全量内容。

## 2. 官方会话内容存档与 `chatrecord`

### 功能、授权与历史范围

**Evidence：E1。** 官方概述将能力定义为企业设置存档员工范围，并通过 API 获取已开启员工的工作沟通内容。[官方：概述](https://developer.work.weixin.qq.com/document/path/91360)

**Evidence：E1。** 使用前需在管理后台配置开启范围、调用 IP 和消息加密公钥；内部会话需告知员工，外部联系人的会话需对方同意。官方还明确不能获取两端均未开启存档员工之间的会话。[官方：使用前帮助](https://developer.work.weixin.qq.com/document/path/91361)

**Evidence：E1。** 开启成员列表接口需要会话存档应用 Secret 对应的 access token，返回实际生效的成员；购买人数不足导致未生效的成员不会返回。这证明普通客户端登录状态不等于具备存档接口权限。[官方：获取会话内容存档开启成员列表](https://developer.work.weixin.qq.com/document/path/91614)

**Evidence：E1。** 外部成员同意状态有独立查询接口，同样要求存档应用凭据。[官方：获取会话同意情况](https://developer.work.weixin.qq.com/document/path/91782)

**Evidence：E1。** SDK FAQ 说明消息在开通并同意后开始存储；只提供向前近 5 天的消息和媒体拉取。旧 `seq` 不会让接口回溯无限历史。[官方：常见问题解答](https://developer.work.weixin.qq.com/document/path/91552)

**适用条件：** 企业管理员已开通相应能力、成员和会话处于有效授权范围、企业持有自己的合法接口凭据，并已及时采集或仍在可拉取窗口内。价格、审核周期及新旧产品版本不在本文作承诺。

### 批量与结构

**Evidence：E1。** 获取内容接口按 `seq` 分页，单次最多 1,000 条。SDK 返回加密存档数据，并由企业持有的密钥和官方 SDK 处理为 JSON；当前页面列出的 SDK v4 更新时间为 2026-11-16，初始化增加证书路径参数。此“官方接口传输解密”与破解客户端数据库是不同路径，本任务未调用其中任何一个。[官方：获取会话内容](https://developer.work.weixin.qq.com/document/path/91774)

**Evidence：E1。** 同页的会话记录类型为 `msgtype=chatrecord`，载荷含 `title` 与 `item` 数组；子项包含 `type`、`msgtime`、`content`、`from_chatroom`。`content` 是对应消息类型的 JSON 字符串，子项 `msgtime` 是秒，外层通用 `msgtime` 是毫秒。子项类型示例包含 `ChatRecordText`、文件、图片、视频、链接、位置和混合内容。[官方：获取会话内容·会话记录消息 / 会话记录消息 item](https://developer.work.weixin.qq.com/document/path/91774)

**Evidence：E2。** WxJava 的 `WxCpChatModel.ChatRecord` 与 `ChatRecordItem` 可作为实现对照，结构确有 `title/item/type/msgtime/content/from_chatroom`；这是存档模型，未声明能从任意客户端窗口取数据。[WxJava：WxCpChatModel.java](https://github.com/wechat-group/WxJava/blob/develop/weixin-java-cp/src/main/java/me/chanjar/weixin/cp/bean/msgaudit/WxCpChatModel.java)

### 是否适用于“已经收到的一张合并转发”

**Evidence：E1 + 工程推断。** `chatrecord.item` 证明官方存档能表达合并记录的子内容。若收到卡片这次事件本身进入了有权限的企业存档流，可以围绕该存档消息获取其结构；接口参数没有“当前窗口句柄”“本地卡片”“剪贴板对象”或“任意已接收卡片 ID”的通用读取入口。[官方：获取会话内容](https://developer.work.weixin.qq.com/document/path/91774)

**未证实：** 开通前已经收到的旧卡片会补入存档；重新复制、打开或转发旧卡片就能绕过历史限制；任意来自外部企业的卡片都会完整留存；子项一定含原始发言人的显示名称；过期附件一定可下载。没有这些前提时，官方存档不能替代本次客户端导出。

## 3. 原生导出、多选和“添加至文档”

| 路线 | Evidence | 已确认内容 | 当前任务适用条件 / 限制 |
| --- | --- | --- | --- |
| Windows 聊天迁移导出 | E1 | 官方帮助称仅 win 端迁移时支持导出，导出仅用于迁移；`.bak` 是加密文件，无法明文读取 | 适合设备迁移，不是 HTML/TXT/JSON 交付；不解密 `.bak`，不将其当现成明文批量出口。[官方：如何管理聊天记录](https://open.work.weixin.qq.com/help2/pc/16757) |
| 批量选择一段消息 | E1 | 腾讯发布的 5.0.6 版本说明确有“批量选择一段消息”能力 | 版本记录来自 App Store，不能直接证明 Windows 合并详情 `ForwardMessageWnd` 支持相同交互，也没证明支持全量复制；只值得做少量原生交互验证。[腾讯官方版本记录](https://apps.apple.com/hk/app/%E4%BC%81%E4%B8%9A%E5%BE%AE%E4%BF%A1/id1189898970?mt=12) |
| 多选后添加至邮件 / 文档 | 未完成 E1 核实 | 本轮找到服务商转载，未核实当前第一方帮助原文及合并详情支持范围，因此不把它当已成立方案 | 即便主会话支持，也可能只添加卡片摘要或可点击卡片，未必展开子消息；创建云文档会引入数据写入，不能在“私人聊天不上传”的前提下直接尝试 |
| AI 总结 / 机器人读聊天 | E1 + E2 | 有智能协作能力；官方 CLI 的消息域主要描述向机器人最近会话推送 | 总结会改写内容，不适合逐字导出；不能从能力名称推断任意旧卡片读取权限。[官方 CLI README](https://github.com/WecomTeam/wecom-cli/blob/main/README.md) |

**建议：** 在整卡对象解析受阻时，才短测原生多选。只做选择、复制和本地读取，先确认选择的是子消息而非外层卡片。不创建云文档、不发邮件、不转发给机器人或外部服务来试验。

## 4. 开源项目逐项筛选

本表评估的是与当前任务和禁令的匹配度，不对项目安全、成熟度或维护质量作未经审计的背书。没有安装或执行任何项目。

| 项目与原始来源 | Evidence / 技术证据 | 对本任务的判断 |
| --- | --- | --- |
| [WecomTeam/wecom-cli](https://github.com/WecomTeam/wecom-cli/blob/main/README.md) | E2：消息域列出向机器人最近对话的单聊/群聊主动推送。文档、微盘等有读取能力；[CLI 参考](https://github.com/WecomTeam/wecom-cli/blob/main/docs/cli-reference.md)说明 schema 在线动态获取 | 真实企业微信工具，可作已授权办公操作入口；未证明能够读取当前个人客户端的旧合并记录。不能因为有 `sessions list` 就当成聊天历史导出器 |
| [wechat-group/WxJava](https://github.com/wechat-group/WxJava/blob/develop/weixin-java-cp/src/main/java/me/chanjar/weixin/cp/api/impl/WxCpMsgAuditServiceImpl.java) | E2：调用 `Finance.GetChatData` 等官方 SDK；模型支持 `chatrecord` | 企业微信官方存档的开源封装，对照结构有价值；仍依赖存档权限和时限，不能读取任意已打开卡片 |
| [NICEXAI/WeWorkFinanceSDK](https://github.com/NICEXAI/WeWorkFinanceSDK) | E2：README 明确基于官方 C SDK；[client.go](https://github.com/NICEXAI/WeWorkFinanceSDK/blob/main/client.go)暴露分页拉取、存档消息处理与媒体获取 | 同属企业侧接口路线，不需要客户端数据库破解；仍不满足无需企业配置导出旧卡片的目标 |
| [TorbenXiong/wecom-archive](https://github.com/TorbenXiong/wecom-archive/blob/main/docs/capability-matrix.md) | E2：能力矩阵第一项明确包含本机源数据发现、**解密**与只读快照；[隐私文档](https://github.com/TorbenXiong/wecom-archive/blob/main/docs/privacy-security.md)也提到派生解密文件 | 虽然支持真正的 Windows 企业微信且声称只读，但数据库解密属于用户禁止范围。只读不等于没有解密。排除，不运行 |
| [nfsqking/wecom-automation](https://github.com/nfsqking/wecom-automation) | E2：项目自己说明首次连接可能激活 UIA 树，过程修改运行中企业微信进程内存；[其 PyPI 说明](https://pypi.org/project/wecom-automation/)还描述数据库读取和解密格式 | 真实企业微信 RPA，但不能用“激活 UIA”来绕过本次自绘窗口限制。当前禁令下不采用，不运行 |
| [cluic/wxauto](https://github.com/cluic/wxauto) | E2：[elements.py](https://github.com/cluic/wxauto/blob/main/wxauto/elements.py)的合并解析打开 `ChatRecordWnd`，读取 UIA 的 `ListControl/TextControl` | 是个人微信路径，不是当前企业微信 `ForwardMessageWnd`。本机 UIA 没正文时，不能照搬；不是免点击的企业微信全量出口 |
| [Hello-Mr-Crab/pywechat](https://github.com/Hello-Mr-Crab/pywechat) | E2：项目定位为 PC 微信 / 微信 4.x 的 Windows 自动化 | “企业微信联系人”可指个人微信里的联系人类别，不证明支持企业微信客户端。未发现满足本任务的整卡批量入口 |
| [hicccc77/WeFlow](https://github.com/hicccc77/WeFlow/blob/main/README.md) | E2：定位为微信聊天导出，首次使用需电脑版微信登录并获取图片密钥 | 未证明支持企业微信 5.0.13.6012，更未证明支持无密钥的任意合并卡片；不作为可用方案 |

## 5. 无注入、无数据库解密的缓存路线

**Evidence：E4。** `CF_HDROP` 表示现存文件的路径列表，可通过标准 Shell API 读取。它本身不携带完整聊天结构，也不保证路径对应所有附件。[Microsoft：Shell Clipboard Formats](https://learn.microsoft.com/en-us/windows/win32/shell/clipboard)

**适用条件与建议：** 用户原生复制若明确提供文件路径，可以在本机仅核验该次复制明确指向的文件；不要从一个缓存路径扩展为扫描整盘、整个账号目录或数据库。未确认格式时保留文件，不尝试解密。读取附件须独立核验存在、大小、格式及与当前消息的关系。

**未证实：** 企业微信当前版本会将任意打开的合并记录以完整明文 JSON/XML 缓存到某个可直接批量读取的固定目录。本轮没有官方文档或项目原始代码证明这一前提。后续本机实验另行确认了明文 SQLite `CacheMapping` 索引，可以和整卡资源标识配合；这不是从加密消息数据库读取正文，详见 [本机验证报告](BULK_ROUTE_LOCAL_VALIDATION.md)。

**判断：** 当前已有整卡剪贴板对象包含屏幕外正文的直接证据，先完成这个对象的确定性解析，比继续探索未经证实的全盘缓存入口更有依据。

## 6. 本轮验证与剩余事项

- 已核实官方存档结构、授权、分页和近 5 天限制；已确认官方原生迁移 `.bak` 的用途和不可明文读取说明。
- 已阅读上述项目自身文档或源码，未把服务商营销文案当官方接口事实。
- 官方开发页面经网页浏览工具打开失败后，使用 PowerShell `Invoke-WebRequest` 直接请求公开 HTTPS 页面，均返回 200；从返回 HTML 提取正文。未登录、未调用业务 API、未获取用户凭据，未运行网页代码。
- 本文没有改动 MVP 源码，没有运行聊天采集，没有修改项目状态文件；只新增本研究文档。
- 主任务随后已完成两份整卡的解析与本地核验；数量、耗时、原图缺失及兼容性范围统一见 [本机验证报告](BULK_ROUTE_LOCAL_VALIDATION.md)。本文中的初始现场反馈保留时间顺序，不代替后续的实测清单。
