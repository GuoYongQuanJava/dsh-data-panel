# dsh-hello-tools

最小可安装的 DSH 组合包（bundle）：注册一个 `hello_tools_ping` 工具，用来验证「从 Git 安装插件」这条链路是通的。工具名带包名前缀，避免和别的插件重名互相遮蔽。

- 零依赖、零构建：入口 `index.js` 只导出 `apply`，工具定义直接写 JSON Schema。
- 一个插件行 `hello-tools`，可在插件页单独开关。

## 安装

本仓库的包在子目录里，安装 spec 必须带 `&path:`：

```text
git+https://github.com/GuoYongQuanJava/dsh-data-panel.git#<完整40位commit>&path:/dsh-hello-tools
```

## 验证

装好并启用后，在任意会话里让 Agent 调用 `hello_tools_ping`：

```text
hello_tools_ping({ "name": "DSH" })
→ Hello, DSH! — dsh-hello-tools 0.2.2
```

## 文件

| 文件 | 作用 |
|---|---|
| `package.json` | 包身份、`dsh.bundle.patch`、`engines.dsh`、`files` 白名单 |
| `cordis.patch.yml` | 被选中时插入的插件行 |
| `index.js` | 插件入口，`apply(ctx)` 注册工具 |
| `locale/*.json` | 插件页显示的中英文标题与描述 |
| `icon.svg` | 插件页图标 |