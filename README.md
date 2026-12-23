# 亮相 · 网页展示资料预览平台

> 上传一个已经做好的展示页 ZIP，平台先做上传前体检，通过后生成一张作品卡和一条**访客不用登录就能打开**的预览链接。

「亮相」是一个轻量的单管理员自托管工具：适合把做好的展示页 ZIP 集中管理、预览、分享和随时下架。平台**不会**替你重新设计或生成页面，也不会改动 ZIP 里的内容；访客看到的就是作者交付的页面本身。

当前版本：**1.5.0**。推荐用 **Docker Compose** 部署（固定 Python 3.12，镜像自带全部运行库，不依赖 Node 或外部数据库）；也可以直接用 Python 3.11+ 本地运行和开发。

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

## 部署到 Ubuntu（Docker Compose，推荐）

服务器需要 Docker Engine 与 Compose 插件。项目不含任何服务器 IP 或口令；下面以文档占位地址 `203.0.113.10` 为例，请替换成自己的 IP 或域名。

### 首次安装

```bash
# Ubuntu 安装 Docker（如已安装可跳过；也可使用 Docker 官方安装方式）
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2
sudo systemctl enable --now docker

# 获取程序并存放到部署目录
sudo git clone https://github.com/lsl1931/liangxiang.git /opt/liangxiang
cd /opt/liangxiang
sudo cp .env.example .env
# 用编辑器打开 /opt/liangxiang/.env，修改地址、端口、数据目录、镜像标签
# 例如：sudo nano /opt/liangxiang/.env
sudo chown root:root .env && sudo chmod 600 .env
sudo install -d -m 0750 ./data
sudo chown -R 10001:10001 ./data

# 构建并启动
sudo docker compose up -d --build
sudo docker compose ps          # 等状态显示 Up … (healthy)
```

首次启动后设置后台口令（不要写入 Git 或镜像）：

```bash
printf '%s\n' '换成你的至少10位强口令' | \
  sudo docker compose exec -T app python run.py set-password --stdin
```

### 容器架构

| 组件/位置 | 作用 |
| --- | --- |
| `Dockerfile` + `liangxiang:1.5.0` 镜像 | Python 3.12 slim、应用源码和随项目携带的运行库；程序文件归 root 只读，容器用户为 UID/GID `10001:10001` |
| 容器 `/data` ↔ 宿主机 `LIANGXIANG_HOST_DATA_DIR` | SQLite、解压后的作品、临时文件都在这里；它是唯一可写持久目录 |
| 宿主机 `80 → 容器 8788` | 公开预览，非特权进程即可监听 |
| 宿主机 `8787 → 容器 8787` | 管理后台 |
| `.env`（权限 600） | 访问地址、数据目录、发布端口、镜像标签；不包含口令 |
| `compose.yaml` | 只读根文件系统、丢弃全部能力、禁止提权、健康检查、`unless-stopped` 重启、日志轮转；单副本运行 |
| `scripts/docker-backup.sh` / `scripts/docker-restore.sh` | 一致性备份、校验和新目录恢复 |

云服务器安全组需要放行 **TCP 80**（访客预览）和 **TCP 8787**（后台）。不要把 8787 无必要地对全网长期开放，不要把数据目录配置为静态网站根目录，也不要执行会波及其他容器的全局 Docker 清理命令。

### 日常运维

```bash
cd /opt/liangxiang
sudo docker compose ps
sudo docker compose logs --tail=80 app
sudo docker compose restart app
sudo docker compose exec -T app python run.py doctor
curl -sS http://127.0.0.1:8787/api/health

# 升级：替换程序文件（保留 .env 和宿主机数据），然后重建容器
sudo docker compose up -d --build
```

升级前可保留旧镜像标签便于回退：

```bash
sudo docker tag liangxiang:1.5.0 liangxiang:1.5.0-prev
# 构建新标签后，如果异常，把 .env 的 LIANGXIANG_IMAGE 改回旧标签并执行 docker compose up -d
```

### 备份

```bash
cd /opt/liangxiang
sudo bash scripts/docker-backup.sh /home/ubuntu/liangxiang-backups
```

脚本会短暂停止应用容器、将宿主数据目录按数值 UID 打包、复制 `.env`、生成 SHA-256 校验文件并重新启动应用。输出目录和文件所有者设为执行 `sudo` 的普通用户，方便 `scp`。备份包含口令哈希与作品，请按私密资料保管，不要提交 Git。

### 迁移到新服务器

1. 在新服务器安装 Docker Engine 与 Compose 插件，并获取同版本程序：`sudo git clone https://github.com/lsl1931/liangxiang.git /opt/liangxiang`（或上传发布目录）。
2. 在旧服务器执行 `cd /opt/liangxiang && sudo bash scripts/docker-backup.sh /home/ubuntu/liangxiang-backups`，把生成的三个文件用 `scp` 复制到新服务器 `/tmp/`。
3. 在新服务器验证校验值，然后恢复到空数据目录：

   ```bash
   cd /tmp
   sha256sum -c liangxiang-backup-*.sha256
   cd /opt/liangxiang
   sudo bash scripts/docker-restore.sh /tmp/liangxiang-data-*.tar.gz /tmp/liangxiang-env-*.env /var/lib/liangxiang /opt/liangxiang/.env
   ```

   恢复脚本拒绝覆盖已有非空数据目录或已有 `.env`；它会保留数据数值属主并统一改为容器所需的 `10001:10001`。
4. 编辑新服务器的 `/opt/liangxiang/.env`：把两个 `BASE_URL` 改成新 IP 或域名，确认 `LIANGXIANG_HOST_DATA_DIR=/var/lib/liangxiang` 和 `LIANGXIANG_IMAGE=liangxiang:1.5.0`。
5. `sudo chown root:root .env && sudo chmod 600 .env`，执行 `sudo docker compose up -d --build`，等状态 healthy，登录核对作品、口令和公开预览。

**重要：** 换服务器后 IP 可能变化，旧 IP 的分享链接不会自动跟着迁移。建议尽早给后台和公开预览绑定固定域名并启用 HTTPS，之后迁移只需切 DNS；域名变化时旧链接仍会失效，需重新发送。Docker 解决的是运行环境和部署一致性，不替代域名规划。

### 以后启用域名 / HTTPS

让 Caddy 或 Nginx 占用宿主机 80/443 并反向代理到容器发布端口。可在 `.env` 把两个 `*_BIND` 改成 `127.0.0.1`、`LIANGXIANG_PUBLIC_PUBLISH_PORT=18080`、`LIANGXIANG_ADMIN_PUBLISH_PORT=18787`，再把 `LIANGXIANG_ADMIN_BASE_URL` / `LIANGXIANG_PUBLIC_BASE_URL` 改成 HTTPS 域名、`LIANGXIANG_COOKIE_SECURE=true`，重建并重启 Compose。不要把代理直接暴露成无认证的数据目录。

> 兼容说明：仓库 `deploy/` 仍保留旧的 systemd 安装脚本与 unit 作为备选/回退，但默认推荐 Docker Compose；首次安装该脚本也不再内置任何服务器地址。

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
├─ Dockerfile / compose.yaml / .dockerignore / .env.example   容器镜像与 Compose 配置
├─ deploy/                 容器健康检查、旧 systemd 回退文件与环境模板
├─ samples/                四个演示 ZIP（合规样本、质量提醒样本、违规样本、缺入口样本）
├─ fixtures/xingye/        演示站的源码与生成后的素材
├─ scripts/                样本与端到端验收、docker-backup.sh、docker-restore.sh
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
