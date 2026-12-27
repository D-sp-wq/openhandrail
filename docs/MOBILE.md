# OpenHandrail 桌面便携版与手机伴侣预览

## 在 Windows 上试用

解压便携包，双击 `OpenHandrail.exe` 打开本机浏览器。默认使用沙盒，网关和听写均关闭。在控制台输入“用计算器计算 12 × 7”，检查任务结果为 84，或输入“给团队发送消息：测试”体验逐次审批。消息只进入模拟发件箱。在进程窗口按 Ctrl+C 退出。删除解压目录即可移除程序，任务历史需先在控制台清空。系统凭据库中曾明确保存的密钥需在模型设置中单独清除。

便携包未经签名。桌面端复用本机浏览器，保留原有 CLI 参数。使用 `OpenHandrail.exe serve --open-browser --dictation` 可显示本地听写按钮。需要浏览器支持本地中文识别、已安装语言包，并由用户授权麦克风。听写只填入草稿，不会自动启动任务。浏览器能力不匹配时使用键盘。默认仍禁止页面访问麦克风。

## 前台截图和离线 OCR

Windows x64 便携版已内置截图助手。退出默认进程后，在解压目录打开 PowerShell。只需要截图时可使用只读驱动。

```powershell
.\OpenHandrail.exe serve --open-browser --driver windows-uia --capture-app notepad.exe
```

打开一份不含隐私的记事本测试文档，在控制台选择「3 秒后截图」，切回记事本并等待。只读取前台窗口的客户区。取消勾选「本地文字识别」可只看图。OCR 使用 Windows 已安装的识别语言包，识别失败时仍可看图。截图服务不把图片或识别文本写入任务历史。文字可能错漏，请核对数字和人名。

- 重复传入 `--capture-app` 可授权多个进程文件名。该授权覆盖同名进程的所有前台窗口，不区分文件路径、窗口或文档。避免授权密码管理器、浏览器等可能显示敏感数据的应用。
- `--mask-region 0,0,320,80` 在 OCR 和缩放前遮黑客户区左上角 320 × 80 个物理像素。按 X,Y,宽,高 指定，可叠加 32 处。窗口移动到不同 DPI 的屏幕后需重新检查遮罩。遇到 UIA 报告密码字段、控件树截断或窗口身份变化会拒绝截图。自绘内容可能不报告敏感字段，部分窗口可能返回黑图。
- 遮罩只影响图像和 OCR，不处理原有的 UIA 控件名称、窗口标题和用户输入。默认不向模型发送 OCR。只有额外开启 `--ocr-context`，使用外部模型规划时才会自动附带授权窗口的识别文字。模型输出可能复述这些文字并进入任务历史。

## 在电脑上运行跨应用流程

```powershell
.\OpenHandrail.exe serve --open-browser --driver windows-input `
  --allow-app charmap --allow-app notepad --capture-app notepad.exe
```

选择本地演示模型，输入「打开字符映射表，然后打开记事本并输入“周五复盘”」。演练和指导只显示当前可规划部分。执行时每步复核，再根据新窗口生成下一步。开启截图后也可将已核对的 OCR 文字生成记事本任务草稿，默认回到演练，提交后文本会保存在电脑上。

可单独授权 `--allow-app mspaint` 打开画图。每个应用最多启动一次，输入只支持新记事本唯一可用编辑区的单行文本。授权启动与截图分别配置。仅支持系统目录中的固定程序。某些 Windows 版本会转交到商店应用或复用已有进程，此时可能打开窗口后停止。无法读回文本时查看验证状态，避免重复输入。请勿同时操作键鼠。紧急停止默认快捷键为 `Ctrl+Alt+Shift+Escape`，不会撤销已完成的动作。

## 注册其他应用和已打开的窗口

在电脑本地使用 `--app 别名=绝对路径` 或 `--window 别名=窗口句柄`。别名以小写英文字母开头，最多 32 个字符，可含数字、下划线和短横线。先在 PowerShell 查看可见窗口，在启动命令里用自己的 EXE 路径和十进制句柄替换示例。

```powershell
Get-Process | Where-Object MainWindowHandle -ne 0 |
  Select-Object ProcessName, MainWindowTitle, MainWindowHandle

.\OpenHandrail.exe serve --open-browser --driver windows-input `
  --app "writer=C:\Tools\My Editor\Writer.exe" --window "notes=123456"
```

选择本地演示模型。每次打开一个应用，可在该应用内追加一个输入或点击动作。由「然后」串联多个应用。

- `打开notes并向“标题”输入“周报”，然后打开writer并输入“周五复盘”`
- `打开notes，然后打开writer并点击“预览”`

控件名与 UIA 的 Name 或 AutomationId 精确匹配。不指定输入框时，窗口内必须只有一个可用编辑区。点击仅支持自定义应用中唯一的按钮，必须放在最后一步，点击送达不代表业务结果已验证。输入无法读回时，后续自动步骤停止。最多 8 步，每个别名最多出现一次。电脑端点击批准后有 3 秒切回原前台窗口。

EXE 启动前复核文件摘要，不接受路径参数、Shell 命令或远端新增应用。启动器转交、窗口复用时可改用已打开的窗口句柄。句柄授权同时绑定进程，关闭应用后重新注册。Windows 如果拒绝切换前台，会停止执行。标签页、文档或弹窗可能在同一进程和窗口中变化。只注册信任的应用，避免注册命令解释器、管理工具、密码管理器或处理敏感文件的窗口。修改授权时重启服务并重新配对。

## 在手机上试用

Android 7.0 及以上可试用本地预览 APK。普通 64 位 ARM 手机使用 `OpenHandrail-Android-arm64-v8a.apk`，x86_64 模拟器或需要双架构时用 `OpenHandrail-Android-arm64-v8a-x86_64.apk`，两者使用同一签名。无需启动 Metro。系统询问安装权限时请核实来源。未上架应用商店。相机权限被拒绝时，电脑端展开「无法扫码」，手机点击「无法扫码，手动配对」粘贴完整配对信息并核对域名与设备指纹。票据有效期两分钟，不要发送给第三方。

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
5. 手机断开或桌面撤销后旧会话失效。独立沙盒任务不会自动取消。手机离线时无法证明请求送达，请在电脑端核对。重启桌面进程需重新扫码。

若扫码后离线，检查两端时间、网络隔离、DNS、证书信任与主机防火墙。不要关闭证书校验。未提供后台推送、设备密钥轮换或多用户登录。

## 在局域网内控制真实 Windows 桌面

先确保上面的沙盒配对可用，再退出服务，换用下面的配置并重新配对。需要保持电脑解锁且有人值守。请替换示例 IP、域名和证书路径。

```powershell
.\OpenHandrail.exe serve --open-browser --driver windows-input `
  --allow-app charmap --allow-app notepad --capture-app notepad.exe `
  --mobile-desktop --mobile-gateway .\handrail-gateway.exe `
  --mobile-ip 192.168.1.23 --mobile-origin https://pc.example.org:9443 `
  --mobile-cert C:\certs\fullchain.pem --mobile-key C:\certs\privkey.pem
```

1. 在电脑配对确认页勾选「真实桌面」，会同时启用暂停、继续与停止。单独勾选「可截取窗口与读取 OCR」后，手机可以按需查看授权前台窗口，包括并非该任务打开的文档。每台设备每 3 秒最多请求一次。自定义应用和句柄参数与上文相同。
2. 只有信任该手机可自行批准每一步时才勾选「逐次审批」。否则在电脑上审阅并批准，倒计时 3 秒内切回原前台窗口。如果提交时前台就是控制台，第一步批准时保持控制台在前台。
3. 手机默认提交到沙盒。选「真实 Windows」并填入示例，先演练，再选择执行。分别审批应用启动和文字输入。在任务详情中可停止任务，或请求一次预览。手机仅能操作自己提交的任务，不能传入程序路径、脚本、坐标或快捷键。新建任务时，若输入框为空且已授权预览和记事本操作，可从预览把识别文字填入演练草稿。请先核对，提交后文字会进入电脑任务历史。
4. 手机保持在桌面伴侣前台。断开配对、撤销、网关退出、授权到期或约 15 秒未收到设备请求时，电脑停止尚未完成的真实任务。网络丢包期间动作仍可能执行，紧急时优先使用电脑热键。断线后不会自动恢复已经停止的任务。

## 连续查看 Windows 主屏

在局域网或中继命令中加入 `--mobile-stream`，在配对确认时单独勾选「请求主屏连续画面」。仅观看时可使用沙盒任务驱动，不必开放真实输入。手机发起请求后，电脑端会显示手机公钥前缀，30 秒内需本机确认。一次限一台设备。电脑的红色浮窗、手机停止按钮、撤销设备和已启用的紧急热键均可停止共享。手机切到后台将请求停止，约 6 秒没有拉帧请求也会终止。单次最多 5 分钟。

**共享整个主屏，包括密码、通知和其他窗口。** 关闭敏感内容。窗口截图的应用白名单、密码字段检查和窗口遮罩不适用于主屏。可重复添加 `--screen-mask 0,0,600,180` 等相对主屏左上角的固定物理像素矩形。主屏尺寸改变时会结束共享。画面以独立的 JPEG 帧传输，最长边 1280 像素，手机按序取最新帧，每次响应后至少间隔 350 毫秒，实际帧率随网络变化。无声音、录屏文件或后台持续捕获。此模式适用于查看任务进度。

## 通过自托管 Go 中继跨公网连接

一台中继实例只服务一台电脑。需要可从两端访问的服务器、两个独立的域名和证书。示例中 `pc.example.org` 和 `relay.example.org` 都解析到服务器。手机访问 TCP 9443，电脑主动连 TCP 9444。电脑不需开放入站端口。中继不应终止 9443 上的手机 TLS，也不要把桌面控制台 8787 暴露到公网。

1. 电脑保管 `pc.example.org` 的 HTTPS 证书链和私钥。只把首张公开证书复制到服务器的 `desktop-public.pem`，用于校验电脑身份。中继另用 `relay.example.org` 自己的证书链和私钥。两者不可共用同一张证书。电脑证书更新时同步更换服务器端的公开证书并重启中继。
2. Linux AMD64 服务器运行以下命令，或在 Windows 服务器使用包内的 `handrail-relay.exe`。防火墙只允许预期客户端访问相应端口。若有固定出口地址，限制 9444 仅允许电脑出口地址。

```sh
chmod +x ./handrail-relay-linux-amd64
./handrail-relay-linux-amd64 -public :9443 -control :9444 \
  -cert relay-fullchain.pem -key relay-key.pem -desktop-cert desktop-public.pem
```

3. 在 Windows 上启动以下命令。需要私有中继 CA 时附加 `--relay-ca C:\certs\relay-ca.pem`。手机仍须信任电脑的 HTTPS 证书。中继模式与 `--mobile-ip` 互斥。

```powershell
.\OpenHandrail.exe serve --open-browser --driver windows-input `
  --allow-app notepad --capture-app notepad.exe --mobile-desktop --mobile-stream `
  --mobile-gateway .\handrail-gateway.exe --mobile-relay relay.example.org:9444 `
  --mobile-origin https://pc.example.org:9443 `
  --mobile-cert C:\certs\pc-fullchain.pem --mobile-key C:\certs\pc-key.pem
```

4. 在电脑的「安全与环境」重新配对。先在手机用演练验证连接，再决定是否开放真实桌面和共享。桌面显示网关进程在线不保证公网线路可达。中继中断时电脑尝试重连，超时停止的操作不会重放。

## 实现和边界

- `apps/desktop` 负责便携启动和打包，`apps/console` 是本机控制台。`src/handrail/companion.py` 负责授权和任务归属，复用 ControlPlane、策略引擎和 SQLite。每个手机沙盒任务独立运行，获准的真实任务使用电脑共享驱动和本地限定语法。任务和步骤会出现在电脑历史中，不要输入真实敏感内容。
- `services/realtime-gateway` 是 Go 标准库实现的独立 TLS 1.3 入口。父进程通过管道传入一次性回环服务密钥和监听配置，管道关闭后退出。桌面管理路径仅供本机单用户使用，不防已控制本机的进程。网关无法代理任意路径、修改模型配置或读取控制台导出。
- `packages/shared-contracts` 共享任务、设备和扫码字段。`packages/mobile-api-client` 实现客户端消息，`packages/provider-sdk` 负责独立对话请求。扫码票据随机、两分钟内单次使用。二维码中的证书指纹用于展示，TLS 身份按系统信任链和主机名验证，未实现客户端证书固定。每次配对生成新 Ed25519 密钥，种子保存在 SecureStore，应用可读取，未实现硬件不可导出密钥。授权保留在桌面内存中，最多八小时。
- 手机只 POST 到 `/api/v1/mobile`。请求头 `X-Device-Key` 和 `X-Signature` 均用 hex。签名覆盖 UTF-8 前缀 `OpenHandrail/mobile/v1\n` 和原始 JSON。消息含 `instance`、`device_id`、`issued_at`（Unix 秒）、随机 `nonce` 和 `op`。时间偏差最多 30 秒。桌面检查设备绑定、授权范围、任务归属和 nonce，再调用已有的任务与审批 API。
- `claim/status/disconnect` 管理配对，`submit/list/detail` 管理本设备任务。相同幂等键重试只创建一次，内容变化则拒绝。前台每两秒轮询，按事件序号补拉，断线时只展示上次确认状态。列表来自桌面最近 100 个任务。每次配对最多提交 100 个任务，桌面同时最多保留 16 个设备。控制命令含 `pause/resume/stop`，停止允许版本滞后。审批 `approve_once/reject` 需要当前版本、步骤与动作哈希，桌面再次校验并检查有效期。审计事件记录设备会话 ID 和命令，不含签名私钥或 QR 票据。
- 连接支持局域网与自托管中继，使用签名 HTTPS 请求和轮询。中继可见连接地址、时序和流量大小。中继与电脑用 TLS 1.3 双向认证，手机 TLS 在电脑网关终止。未提供托管服务、独立身份服务、令牌轮换、WebSocket、APNs/FCM、App Intents 或 Android Accessibility。

## 从源码构建和验证

Windows 源码运行截图功能前，先用 `python apps/desktop/vision/build.py` 编译助手，需要系统 .NET Framework 4.x x64 编译器与 WinRT 元数据。便携打包时自动编译。可选测试 `python tests/cross-device/run.py --windows-fixture --relay` 会注册两个临时应用并发送真实键鼠输入，仅在空闲的交互式测试桌面运行。测试覆盖两次启动、四次审批、两个编辑区文字回读、密码字段阻断、遮罩 OCR 及使用模拟帧的中继传输。

Android 构建需要 JDK 17、SDK 36、Build Tools 36.0.0、NDK 27.1.12297006 和 CMake 3.22.1。设置 JAVA_HOME 和 ANDROID_HOME，安装移动端依赖后运行 `./apps/mobile/build-android.ps1`。双架构附加 `-Architectures "arm64-v8a,x86_64"`。使用 dist 目录中的已重新签名并验证的 APK。签名文件位于当前 Windows 用户的 `%LOCALAPPDATA%\OpenHandrailSigning`，密码用当前用户 DPAPI 保护，不随安装包分发。后续覆盖安装需使用相同密钥。请妥善保管，迁移账户前安排签名备份。

iOS 需在已配置 Xcode、CocoaPods、Apple 开发签名身份与已注册设备描述文件的 Mac 上，安装移动端依赖并设置 APPLE_TEAM_ID 后运行 `bash apps/mobile/build-ios.sh`。Windows 上的 Hermes 导出不能直接安装到 iPhone。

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
python tests/cross-device/run.py --relay
```

跨端测试只使用回环地址，临时生成测试证书，单独的 Node 进程信任该证书。测试连接真实 Go 网关、Python 控制面和 TypeScript 客户端，验证审批、状态回读、停止、拒绝篡改与重放、撤销和断网提示。未运行真机相机、语音或真实模型测试。
