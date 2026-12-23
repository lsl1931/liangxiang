# 亮相 · 网页展示资料预览平台

> 上传一个已经做好的展示页 ZIP，平台先做上传前体检，通过后生成一张作品卡和一条**访客不用登录就能打开**的预览链接。

「亮相」是一个轻量的单管理员自托管工具：适合把做好的展示页 ZIP 集中管理、预览、分享和随时下架。平台**不会**替你重新设计或生成页面，也不会改动 ZIP 里的内容；访客看到的就是作者交付的页面本身。

当前版本：**1.4.0**。运行只需要 Python 3.11+，不依赖 Node 构建、Docker、外部数据库或额外的中间件。

![作品架](docs/screenshots/admin-dashboard.png)

## 功能

- **作品架**：拖入或选择一个 `.zip`，自动体检、解压、保存，生成作品卡和带随机标识的预览链接。
- **上传前体检**：按当前展示页交付规则逐项检查体积、路径、文件类型、入口、HTML/CSS/JS/SVG、JSON 与 manifest；通过后才生成链接，不通过会给出具体原因。
- **质量提醒**：单图大小、总包大小、BGM 播放方式等超出建议线时只做黄色提醒，不阻止上传；真机体验固定列为「还需真机确认」。
- **公开预览**：访客无需账号，手机、Pad、桌面浏览器都能打开；预览服务与后台分离，并给上传页面加限制性安全响应头。
- **二维码分享**：每张卡或详情里可打开大二维码弹窗，复制链接或下载 SVG；独立 SVG 与二维码接口只对已登录管理员开放。
- **管理动作**：改名、换封面、设有效期、换新链接、暂停/恢复展示。
- **删除资料**：每张作品卡底部都有明显的「删除资料」按钮；二次确认写明会删除资料文件、预览链接、二维码和浏览记录且无法恢复。取消不会改动，确认后彻底清除。
- **单人后台安全**：加盐慢哈希口令、HttpOnly/SameSite Cookie、CSRF 令牌、来源检查与登录限流。

| 作品详情与分享 | 二维码弹窗 |
| --- | --- |
| ![作品详情](docs/screenshots/admin-drawer-top.png) | ![二维码](docs/screenshots/admin-qr-dialog.png) |

| 暂停展示（可恢复） | 删除资料确认 |
| --- | --- |
| ![暂停展示](docs/screenshots/admin-drawer-paused.png) | ![删除确认](docs/screenshots/admin-delete-confirm.png) |

更多界面在 [`docs/screenshots/`](docs/screenshots/)。

## 上传体检规则

静态检查的硬门槛在 `app/audit.py` 中，当前按一套面向 HTML 展示页 ZIP 的正式交付校验规则实现。接入自己的平台时，可以直接按实际规则修改那里；不要把体检结论当作对未知页面的安全或兼容性保证。

### 会阻止上传的硬规则

| 范围 | 规则 |
| --- | --- |
| ZIP 与容量 | ZIP 可读且非空，最大 **20 MB**；解压后不超过 **12 MB**、最多 **200 个文件**、任意单文件不超过 **4 MB**、`index.html` 不超过 **2 MB**；不能有空文件 |
| 路径 | 不允许 `../` 穿越、绝对路径、控制字符、超过 **240 字符**的路径；`./` 与多余 `/` 会先规范化，规范化后同一路径只能出现一次 |
| 入口与文件类型 | 必须有根入口 `index.html`（准确小写），不能再有其他 `.html` 文件；ZIP 只有一个公共顶层文件夹时会自动剥掉；`__MACOSX/` 与 `.DS_Store` 会被忽略。仅允许：`html`（仅入口）、`css`、`js`、`json`、`jpg/jpeg/png/webp/gif/svg`、`woff/woff2/ttf`、`mp3/wav` |
| HTML | 必须有 `<meta name="viewport">`；禁止 `form`、`iframe`、`object`、`embed`、`base`、`video`、`portal`；禁止 `meta[http-equiv]`；`<a>` 不能带 `target`，非空 `<a href>` 只能是以 `#` 开头的页内锚点 |
| 资源引用 | 检查 `src`、`href`、`poster`、`data`、`action`、`srcset`、内联 `style`、`<style>`、全部 CSS 的 `url()` / `@import`、SVG 与 manifest 引用；本地文件必须真实存在且路径大小写一致。禁止外链、`//`、`/` 开头绝对路径及 `ws/wss/ftp/mailto/tel/javascript:` 等地址；`data:` / `blob:` 按引用场景限制，图片和 CSS `url()` 中允许 data 图片与 CSS SVG，`<script src>`、`<link href>`、`<a href>` 等不允许 |
| 脚本 | 扫描全部内联 `<script>` 和 `.js`：`fetch(`、`XMLHttpRequest`、`WebSocket(`、`sendBeacon(`、`localStorage`、`sessionStorage`、`document.cookie`、`window.top/parent/opener`、`window.open(`、`location.assign(`/`replace(`、`navigator.serviceWorker`、`importScripts(`、`new Worker(`/`SharedWorker(`、`eval(`、`new Function(` |
| SVG | 独立 `.svg` 不能包含 `script`、`foreignObject`、`iframe`、`object`、`embed`、`a`，不能引用包外、缺失或不允许的地址 |
| JSON 与 manifest | 每个 `.json` 必须是合法对象；根目录 `showcase-manifest.json` 可选，`entry` 非空时必须是 `index.html`，`bgm.file` 非空时必须是存在的包内文件；清单 `title` 优先于 HTML `<title>`，超过 **160 字符**会拒绝，没有标题时使用默认标题「陪玩展示页」 |

### 只提醒、不阻止上传的质量建议

- 单张图片尽量 ≤ 250 KB、交付质量线 ≤ 400 KB；长边 ≤ 2000 px，首屏外懒加载，标注宽高。
- 总包尽量 ≤ 6 MB、首屏尽量 ≤ 1.5 MB；字体最多两个、优先 woff2；动效优先 `transform/opacity`，尊重减少动效设置。
- BGM 由用户点击后播放，建议 `preload="none"`、不要 `autoplay`；右下角为平台的悬浮入口留空间。
- 单图超过建议线、总包超过 6 MB、BGM `autoplay` / `preload="auto"` 会显示黄色「改进提醒」；真实点击播放、三档视口与微信内表现固定列为「还需真机确认」。

### 不是硬规则的项

`index.html` 和 `assets/` 以外的合法目录、普通文件名大小写混合、可选 manifest、任意合法路径下的 `.mp3`/`.wav`、CSS SVG 噪点、非强制 WebP、非强制 `<meta charset>` 或 `<title>` 都不会阻止上传。带公共顶层目录、空格或中文的合法文件名会保留实际路径并可预览。

演示样本在 `samples/`：

- `xingye-showcase.zip`：完全合规、无提醒的原创演示页；
- `warnings-only-demo.zip`：全部合法但超出质量建议，会通过并显示 3 项提醒；
- `invalid-for-audit-demo.zip`：故意违反多项硬规则，会被拒绝并列出原因；
- `missing-index-demo.zip`：缺少根入口，会被拒绝。

## 快速开始

只需要 Python 3.11+。`vendor/` 已随项目自带纯 Python 的 Waitress 与 qrcode，不需要安装第三方依赖。

```powershell
# Windows PowerShell
$env:LIANGXIANG_ADMIN_PASSWORD="请换成至少10位的本地测试口令"
$env:LIANGXIANG_DATA_DIR="$PWD\data-local"
python run.py serve
# 打开 http://127.0.0.1:8787；公开预览在 http://127.0.0.1:8788/s/...
```

```bash
# Linux / macOS
LIANGXIANG_ADMIN_PASSWORD='请换成至少10位的本地测试口令' \
LIANGXIANG_DATA_DIR=./data-local python3 run.py serve
```

后台打开后输入设定的口令即可上传 ZIP。`data-local/`、日志和 `.env` 等已写入 `.gitignore`，不要提交到仓库。更多命令：

```bash
python -m unittest discover -s tests -v   # 29 项单元与集成测试
python scripts/e2e_test.py                 # 真实 Chrome 全流程验收；需要 Playwright + Chrome，自起临时服务器
python scripts/build_samples.py            # 重新生成演示图片、BGM 和四个样本 ZIP；需要 Pillow、NumPy、FFmpeg
```

`scripts/e2e_test.py` 与单元测试不接触生产数据。当前验证覆盖：硬规则拒绝、只超质量建议可上传、公共顶层目录剥离、大小写/空格/中文资源、四种视口、音乐播放、暂停恢复、二维码、改口令、卡片删除取消/确认等。

## 部署到 Ubuntu（systemd）

下面以占位 IP `203.0.113.10` 演示，替换成你自己的服务器地址。**首次安装需要显式传入 `ADMIN_BASE_URL` 和 `PUBLIC_BASE_URL`**；`deploy/install.sh` 不内置任何服务器地址。

```bash
# 在服务器上准备好运行文件后执行（需要 root）
sudo env ADMIN_BASE_URL=http://203.0.113.10:8787 \
  PUBLIC_BASE_URL=http://203.0.113.10 \
  ADMIN_PORT=8787 PUBLIC_PORT=80 COOKIE_SECURE=false \
  bash deploy/install.sh .
```

首次安装后设置后台口令（不要把它写进脚本或提交到 Git）：

```bash
printf '%s\n' '换成你的至少10位强口令' | \
  sudo -u liangxiang env LIANGXIANG_DATA_DIR=/var/lib/liangxiang \
  /usr/bin/python3 /opt/liangxiang/run.py set-password --stdin
```

部署位置：

| 位置 | 内容 |
| --- | --- |
| `/opt/liangxiang/` | 程序文件，root 只读所有 |
| `/etc/liangxiang/liangxiang.env` | 服务器配置（权限 600，只含端口/访问地址，不含口令） |
| `/var/lib/liangxiang/liangxiang.sqlite3` | 作品信息、登录会话、口令哈希、浏览记录 |
| `/var/lib/liangxiang/projects/<内部编号>/` | 解压后的展示页文件 |
| `/etc/systemd/system/liangxiang.service` | 常驻服务，开机自启、异常自动重启 |

云服务器还需在安全组放行 **TCP 80**（访客预览）和 **TCP 8787**（管理后台）；如果暂时不用后台上传，可以关闭 8787 的临时入口。不要把后台端口无必要地暴露给所有人，也不要把数据目录配置为静态网站根目录。

常用运维：

```bash
sudo systemctl status liangxiang.service
sudo journalctl -u liangxiang.service -n 80 --no-pager
sudo systemctl restart liangxiang.service
sudo -u liangxiang env LIANGXIANG_DATA_DIR=/var/lib/liangxiang \
  /usr/bin/python3 /opt/liangxiang/run.py set-password
sudo tar -czf ~/liangxiang-data-$(date +%F).tar.gz -C /var/lib liangxiang
```

升级时用新的 `app/`、`web/`、`vendor/`、`deploy/`、`run.py` 重新运行 `deploy/install.sh`；脚本会保留已有配置、口令、作品和数据库。如果以后有域名，建议给后台和预览分别配置 HTTPS 域名，并把 `LIANGXIANG_COOKIE_SECURE=true`。

## 安全设计

- 管理后台在 8787、公开预览在 80，两者使用不同来源；上传的 HTML 在公开预览来源运行，不能读取后台 Cookie。
- 预览响应带限制性 CSP、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer` 与 `frame-ancestors 'none'`，并对上传页面的外部请求、表单和嵌入加浏览器层限制。
- 口令只保存加盐慢哈希；会话存在服务端，Cookie 为 HttpOnly + SameSite；写操作还校验 CSRF 与 Origin。
- 请只使用你信任的 ZIP；静态体检不能替代恶意文件检测、WAF 或 HTTPS 反向代理。**不要把真实管理口令、私钥、数据目录或未脱敏的截图提交到 Git。**

## 目录结构

```text
亮相平台/
├─ app/                    后端：体检规则、认证、数据库、管理接口、公开预览服务
├─ web/                    后台界面：原创 HTML / CSS / JavaScript / SVG
├─ vendor/                 纯 Python 运行库：Waitress、qrcode 及其许可证
├─ deploy/                 systemd 服务、环境配置模板、安装/升级脚本
├─ samples/                四个演示 ZIP（合规样本、质量提醒样本、违规样本、缺入口样本）
├─ fixtures/xingye/        演示站的源码与生成后的素材
├─ scripts/                样本生成脚本、真实浏览器端到端脚本
├─ tests/                  单元测试与服务端集成测试
├─ docs/screenshots/       演示样本的界面截图
├─ run.py                  启动入口：serve / set-password / doctor
├─ LICENSE.md              PolyForm Noncommercial License 1.0.0 全文
└─ README.md               本说明
```

## 许可证与使用范围

Copyright © 2026 lsl1931.

本项目采用 **PolyForm Noncommercial License 1.0.0**，完整条款以 [`LICENSE.md`](LICENSE.md) 为准。**这不是 OSI 认可的开源许可证，而是源码公开的非商业许可。**

用大白话说：

- 允许个人、学习、研究、公益等**非商业目的**使用、修改和分发本项目；
- 再分发时请保留版权声明与许可声明，并遵守 `LICENSE.md` 的全部条款；
- **未经版权人事先明确授权，不得将本项目或其修改版用于商业目的**，包括对外提供收费服务、作为收费产品的一部分或商业机构以营利为目的的使用；
- 本软件按“现状”提供，不附带任何明示或默示担保。

如果你需要商业使用授权，请通过 GitHub 联系仓库所有者 [@lsl1931](https://github.com/lsl1931) 单独取得许可。以上中文仅为便于理解的摘要，不构成法律意见，也不替代 `LICENSE.md` 的正式条款。

`vendor/` 内第三方运行库的版权与许可证归各自作者所有，详见对应目录中的许可证文件。
