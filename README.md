# offline-html

可编辑、可批注的单文件离线汇报模板，用于展示文档、表格、媒体和交互组件。

下载 [offline-report.html](offline-report.html)，用桌面浏览器打开。主文件用六章、十三个小节演示阅读、汇报、图表和批注，其中有六条示例讨论。制作自己的报告时，从文件菜单选择「创建空白模板」。

其他文件说明：
- [offline-report-v2.html](offline-report-v2.html)：保留归档版（暖米色背景与深黑正文配色参考）。
- [experiments/offline-report-editorial.html](experiments/offline-report-editorial.html)：样式与主题拓展实验版（去灰条极简组件、开头无框出处与摘要、支持「暖米墨黑 / 清雾松绿」双主题切换）。
- [experiments/hero-abstract-compare.html](experiments/hero-abstract-compare.html)：文档开头摘要与出处样式的 4 方向静态对比页。

- 点击「汇报模式」按主题讲解。阅读与汇报都可点击「编辑正文」修改原文或插入组件。
- 选中文字后，用浮动按钮或 Ctrl／⌘ + Alt + M 批注。桌面可切换「集中列表」和「随正文排列」，两种排列都支持按当前章节或全文查阅。批注直接填写意图和内容，解决与删除在卡片上操作。侧栏「导出」提供 Markdown 清单和 AI 修订指令 JSON。
- 插入菜单提供段落、双栏、折叠内容、页签、表格、图片／GIF／视频和条形图。媒体随 HTML 内嵌。
- 在支持原文件写回的桌面浏览器中，点击「连接原文件」，选择当前这份 HTML 并允许写入。等待顶栏显示「已保存」后即可关闭。受限环境可从文件菜单导出副本。

由 AI 添加动态图表或指标面板时，给脚本生成内容的容器加上 `data-rsi-render`。这样导出的报告再次打开时，每项指标只生成一次。参见[动态组件示例](docs/动态组件.md)。

AI 修改正文或应用批注后，可以在仓库根目录运行只读检查。把下方文件名换成实际要交付的 HTML。

```sh
python3 scripts/check_saved_report.py 我的汇报.html
```

成功时会输出章节、小节、批注、留言和组件统计。改写引文或删除整段后，原批注与回复可以继续保留，检查仍然通过。`anchor_notes` 记录这些批注在当前文件中的定位状态，方便需要时查阅。用投屏窗口翻页、打开图表、导出并重开一次，可进一步验证实际交付体验。

设计与验证见[产品需求](docs/设计方案.md)、[批注设计](docs/批注设计.md)、[组件与编辑引擎调研](docs/组件与编辑引擎调研.md)及[回归记录](docs/完整HTML回归.md)。
