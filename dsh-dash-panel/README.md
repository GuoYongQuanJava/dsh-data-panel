# 实验数据辅助分析 · dsh-dash-panel

Windows x64 的 DeepSeek Harness 插件。打开一个会话，在「面板」旁点击「实验数据辅助分析」即可打开右侧栏。没有测试用例面板时，入口会放在会话标签行末尾。重复点击聚焦已有标签。可使用右侧栏自带的全屏按钮查看宽表。

## 文件与历史

- 通过「选择文件」打开 Windows 文件选择器，选择本地 .acmi 文件，确认后点击「开始分析」。单个文件及解包后的内容上限为 32 MiB。
- 浏览器拖放不能提供可信路径。拖入后点「开始分析」，在系统选择器中再选同一原件关联路径。若取消选择，仅上传副本，原件无法联删。
- 当前报告按会话记录，工作区内共享历史。分析结果和事件来自本机 Dash。问答时模型可以收到文件名、统计和部分事件，请留意实验数据的保密要求。
- **删除历史可能同时回收原文件。** 请逐字核对 Windows 确认框中的绝对路径。默认选项为否。核对文件身份、修改时间和内容后调用 Windows 回收操作，失败时保留历史。原文件缺失、已变化或未关联时，只能确认删除保存的副本。重复导入同一文件会产生多条历史，其他副本仍可回看。对话请求删除也需本人在系统弹窗中确认。
- 数据保存于 DSH_HOME/plugin-data/dsh-dash-panel/workspaces 下的工作区散列目录，默认在用户的 .dsh 目录内。原独立版历史不会自动导入。请勿将数据库提交到仓库。

## DeepSeek 联动

插件注册 dash_panel 工具。可以请求「打开实验数据辅助分析并加载工作区里的 sample.acmi」「总结当前报告，列出最早的异常点」「把图表切换到高度柱状图，只看前 10 秒」「比较最近两份历史报告」。工具仅直接读取当前工作区内的本地 .acmi 文件，其他路径请手动选择。

| action | 输入和行为 |
| --- | --- |
| open / history | 打开当前会话的分析标签或读取最近 100 条历史 |
| load / restore | path 为工作区路径，id 为历史 ID |
| summary / compare | 当前完整报告摘要，或按 ids 中的两个历史 ID 返回两份统计。统计最多 24 个指标、最早 30 个事件，候选对象与指标各最多列 100 个 |
| chart | view 为 line、scatter、bar、area、histogram、box、heatmap、track 或 objects。group 和 metric 使用摘要中的原值。可同时指定开始和结束秒数 start、end，仅过滤主图，点击「恢复全部时间」重置 |
| request_delete | id 指定待确认的记录，仅发起请求 |

## 安装和更新

使用与 dsh-data-panel 相同的 Bundle 与插件市场。完全退出桌面端后执行以下本地开发安装命令，路径按实际位置调整。

~~~powershell
dsh plugin --profile desktop add file:F:/插件开发/dsh-data-panel/dsh-dash-panel
~~~

本地 file: 安装跨盘时可能为复制，源码修改后需重新安装。发布版使用仓库 docs/index.json 中固定提交的 Git 子目录，从插件市场刷新和更新。更新前修改 package.json 的版本号。推送到 main 后由 plugin-index.yml 执行 node tools/release.mjs dsh-dash-panel --ci。不要直接把尚未推送的本地提交作为可下载版本发布。

离线运行时来自 ACMI-Dash-Windows-x64.zip 的 runtime 子目录，保留 Python 和依赖的许可证。首次打开或调用工具时校验 vendor/runtime.zip 并解压至用户数据目录，使用本地随机端口，不依赖系统 Python 或联网安装。关闭分析标签约 5 分钟后释放空闲服务，禁用插件或退出宿主会关闭服务。重打运行包时请同步更新 lib/service.js 中的 SHA-256。

## 开发验证

在本目录执行 npm test、python -B -m unittest discover -s test 和 python -B -X utf8 test/chat-ui.py。开发侧需要 Python 3.12、requirements.txt 中的依赖、Playwright 和 Edge。test/host-ui.py 使用 TEST_URL 指定的本地测试 Harness Web 页面，--smoke 模式要求独立的未登录测试配置和标题为 DSH Dash UI smoke test 的测试会话。请勿对个人配置执行该模式。
