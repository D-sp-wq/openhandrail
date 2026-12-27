# OpenHandrail 桌面便携版与手机伴侣预览

## 在 Windows 上试用

解压便携包，双击 `OpenHandrail.exe` 打开本机浏览器。默认使用沙盒，网关和听写均关闭。在控制台输入“用计算器计算 12 × 7”，检查任务结果为 84，或输入“给团队发送消息：测试”体验逐次审批。消息只进入模拟发件箱。在进程窗口按 Ctrl+C 退出。删除解压目录即可移除程序，任务历史需先在控制台清空。系统凭据库中曾明确保存的密钥需在模型设置中单独清除。

便携包未经签名。桌面端复用本机浏览器，保留原有 CLI 参数。使用 `OpenHandrail.exe serve --open-browser --dictation` 可显示本地听写按钮。需要浏览器支持本地中文识别、已安装语言包，并由用户授权麦克风。听写只填入草稿，不会自动启动任务。浏览器能力不匹配时使用键盘。默认仍禁止页面访问麦克风。

## 在手机上试用

源码目录 `apps/mobile` 为 Expo 工程，使用 Node 24，按访客模式运行，当前每台手机保存一个桌面会话。开发环境执行以下命令。

```sh
cd apps/mobile
npm ci
npm run check
npm run bundle
npm start
```

开发服务器的项目二维码用于打开 App。进入 App 后再扫电脑“安全与环境”页面的一次性配对码。使用匹配该项目 SDK 的开发环境，或在配置 Android SDK 的机器上执行 `npx expo run:android`，在有 Xcode 的 Mac 上执行 `npx expo run:ios`。bundle 只生成 JS/Hermes 资源，安装包、相机和系统权限需要在相应平台单独验证。

**手机助手**无需桌面。填写 OpenAI 兼容服务的 HTTPS Base URL、模型 ID 和必要的 API Key。客户端追加 `/chat/completions`，不跟随重定向。对话会将本次问题和最近四轮消息发给所选服务，图片需模型支持视觉。可选择一份 TXT/Markdown（32 KiB 以内）或 PNG/JPEG（2 MiB 以内），每次发送附件都需确认。对话只保留在内存中，模型配置与密钥单独存在 SecureStore，清除按钮可一并删除。系统键盘听写由系统提供，App 没有持续录音或跨应用操作功能。

## 开启局域网配对

电脑需要一个固定的私网 IPv4、手机能解析并访问的 HTTPS 域名，以及**手机系统信任且域名匹配**的 PEM 证书链和私钥。使用自己的证书和路径替换示例值。不要把私钥放进仓库、控制台静态目录或分发包。无需转发公网端口，也不要暴露本机控制台。先退出默认进程，再在解压目录中运行以下 PowerShell 命令。

```powershell
.\OpenHandrail.exe serve --open-browser --driver sandbox `
  --mobile-gateway .\handrail-gateway.exe `
  --mobile-ip 192.168.1.23 --mobile-origin https://pc.example.org:9443 `
  --mobile-cert C:\certs\fullchain.pem --mobile-key C:\certs\privkey.pem
```

1. 桌面控制台点击「安全边界」→「安全与环境」→「添加手机」。
2. 手机选择「桌面伴侣」，扫描上述配对码。核对电脑和 HTTPS 域名，点击「请求配对」。
3. 核对两端显示的 16 位手机公钥前缀。桌面端默认只授予提交与查看本机任务的权限。按需勾选“暂停、继续与停止”和“逐次审批”，确认配对。
4. 手机输入“给团队发送消息：接口审批测试”，选择执行。核对沙盒中的动作、风险与有效期，批准一次、拒绝或停止。演练和指导不执行动作。
5. 手机断开或桌面撤销后旧会话立即失效，正在运行的任务不会自动取消。需要取消时先停止任务。手机离线时无法证明请求送达，请在电脑端核对。重启桌面进程需重新扫码。

若相机不可用，检查权限。若扫码后离线，检查两端时间、局域网隔离、DNS、证书信任与主机防火墙。不要关闭证书校验。未提供跨网中继、后台推送、屏幕流、设备密钥轮换或多用户登录。

## 实现和边界

- `apps/desktop` 负责便携启动和打包，`apps/console` 是现有控制台。`src/handrail/companion.py` 负责授权和任务归属，复用 ControlPlane、策略引擎和 SQLite。网关仅允许 sandbox + demo。每个手机任务拥有独立沙盒，审批恢复仍使用原沙盒，任务结束后释放。任务和步骤会出现在电脑的本地历史中，不要在测试沙盒里输入真实敏感内容。
- `services/realtime-gateway` 是 Go 标准库实现的独立 TLS 1.3 入口。父进程通过管道传入一次性回环服务密钥和监听配置，管道关闭后退出。桌面管理路径仅供本机单用户使用，不防已控制本机的进程。网关无法代理任意路径、修改模型配置或读取控制台导出。
- `packages/shared-contracts` 共享任务、设备和扫码字段。`packages/mobile-api-client` 实现客户端消息，`packages/provider-sdk` 负责独立对话请求。扫码票据随机、两分钟内单次使用。二维码中的证书指纹用于展示，TLS 身份按系统信任链和主机名验证，未实现客户端证书固定。每次配对生成新 Ed25519 密钥，种子保存在 SecureStore，应用可读取，未实现硬件不可导出密钥。授权保留在桌面内存中，最多八小时。
- 手机只 POST 到 `/api/v1/mobile`。请求头 `X-Device-Key` 和 `X-Signature` 均用 hex。签名覆盖 UTF-8 前缀 `OpenHandrail/mobile/v1\n` 和原始 JSON。消息含 `instance`、`device_id`、`issued_at`（Unix 秒）、随机 `nonce` 和 `op`。时间偏差最多 30 秒。桌面检查设备绑定、授权范围、任务归属和 nonce，再调用已有的任务与审批 API。
- `claim/status/disconnect` 管理配对，`submit/list/detail` 管理本设备任务。相同幂等键重试只创建一次，内容变化则拒绝。前台每两秒轮询，按事件序号补拉，断线时只展示上次确认状态。列表来自桌面最近 100 个任务。每次配对最多提交 100 个任务，桌面同时最多保留 16 个设备。控制命令含 `pause/resume/stop`，停止允许版本滞后。审批 `approve_once/reject` 需要当前版本、步骤与动作哈希，桌面再次校验并检查有效期。审计事件记录设备会话 ID 和命令，不含签名私钥或 QR 票据。
- 当前为局域网预览，使用签名 HTTPS 请求与轮询。路线图中的独立身份服务、令牌轮换、WebSocket、APNs/FCM、App Intents、Android Accessibility、真机兼容与商店审核仍待完成。

## 从源码构建和验证

在根目录准备 Python 3.11+、Go 1.23+、Node.js 24 和 OpenSSL。下列命令从源码构建便携包，输出到 `dist/`，没有发布或签名操作。

```sh
python -m pip install -e . pyinstaller
npm --prefix apps/console ci
npm --prefix apps/mobile ci
python apps/desktop/build.py
python -m unittest discover -s tests -q
npm --prefix apps/console test
npm --prefix apps/mobile run check
npm --prefix apps/mobile run bundle
python tests/cross-device/run.py
```

跨端测试只使用回环地址，临时生成测试证书，单独的 Node 进程信任该证书。测试连接真实 Go 网关、Python 控制面和 TypeScript 客户端，验证审批、状态回读、停止、拒绝篡改与重放、撤销和断网提示。未运行真机相机、语音或真实模型测试。
