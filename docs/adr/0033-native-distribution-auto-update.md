# ADR 0033 原生桌面分发与自动更新（三平台签名/公证、校验和清单、验签失败保留现版本）

状态：Preview。承接 [ADR 0020](0020-native-desktop-shell.md) 的 Electron 桌面壳与 NSIS 预览构建、[ADR 0001](0001-server-side-safety-boundary.md) 的服务端安全边界，为 spec 5.8 补齐三平台分发流水线、代码签名/公证、`ReleaseArtifact` 清单与自动更新验签。扩展 `apps/desktop/build.py`、新增 `src/handrail/update.py`，并强化 `apps/desktop/shell/policy.cjs`（见 design.md §2.1.3(7)、§2.2.2(I)、§2.3.2）。

## 背景

现状只有未签名的 Windows NSIS 预览与便携 zip：没有 macOS/Linux 安装包、没有代码签名/公证、没有校验和清单，也没有自动更新校验。用户下载运行无法确认产物来源与完整性，更新链路一旦被劫持就可能安装被篡改的包。若把"构建/更新"直接做成"能跑就算成功"，会产生"假装签名/假装构建"的诚实性风险，违背项目"不夸大平台能力"的承诺。

## 决策

采用 **"流水线内签名/公证、未签名如实标注、更新验签失败保留现版本"** 的原生分发：

1. **三平台流水线，能构建才构建**：`apps/desktop/build.py` 扩展为 `--target {win,mac,linux} --sign --notarize --out DIR`。
   - **Windows** 沿用现有便携 zip（PyInstaller）构建，NSIS 安装包仍由 `npm run package`（electron-builder）产出，脚本不改其行为。
   - **macOS**（app bundle/dmg）与 **Linux**（AppImage/deb）为骨架：仅在目标平台且 electron-builder 工具链就绪时构建；**非目标平台或缺少工具链时明确报错、退出码 2，绝不假装成功**（当前 Windows 环境无法真实验签 macOS/Linux 包，如实标注未实测）。
2. **签名/公证为可选步骤、缺证书如实标注不阻断**：Windows `signtool`、macOS `codesign`、macOS `notarytool` 作为可选步骤。缺少证书/身份/工具时，产物照常生成但 `signed=false`/`notarized=false` 并写明原因，继续预览构建（不阻断开发），**不伪造签名成功**。
3. **`ReleaseArtifact` 清单 + 校验和**：定义 `ReleaseArtifact`（`platform/version/signed/notarized/checksum/artifact_path` 等），构建后生成 `release-manifest.json`（JSON）与 sha256sum 兼容的 `SHA256SUMS`，未签名/未公证在清单中如实标注；校验和复用 `scripts/checksums.py`。`ReleaseArtifact` 作为发布清单随产物分发，不入运行时库。
4. **自动更新验签、失败保留现版本**：新增 `src/handrail/update.py` 的 `UpdateVerifier.verify(package, checksum, signature)`：
   - 更新包**仅从受信通道拉取**（构造参数 `trusted_sources` 来源 URL 白名单；来源不受信 `UPDATE_SOURCE_UNTRUSTED`）；
   - **校验和比对**（SHA-256，`hmac.compare_digest`）不符 → `UPDATE_CHECKSUM_MISMATCH`；
   - **清单签名验签**（标准库 `hmac`+`hashlib` 的 HMAC-SHA256 清单签名模型，或调用系统工具并 mock 测试）不通过/缺签名 → `UPDATE_SIGNATURE_INVALID`；
   - 任一失败**均拒绝安装并保留当前版本**，返回结构化结果；`check_for_update` 不阻塞主流程、失败静默降级（吞异常返回结构化结果）。
5. **桌面壳不绕过服务端策略**：复核并强化 `apps/desktop/shell/policy.cjs` 的 Host/Origin/CSP/审批与授权目标白名单——会话 `onBeforeRequest` 仅放行同一本地服务来源，新增发送头校验（`onBeforeSendHeaders`）拒绝伪造 `Origin`/跨站 `Sec-Fetch-Site`/非法 `Host` 的**写请求**；壳只做"更严格"的额外拦截，最终 Host/Origin/CSP/审批仍由服务端 `server.py` 强制，二者叠加生效。

## 影响

- 新增 `src/handrail/update.py`（`UpdateVerifier`、`UpdateVerificationResult` 与 `UPDATE_*` 错误码）；`apps/desktop/build.py` 重写为可导入的流水线模块（`ReleaseArtifact`、`build_*`、`sign_*`/`notarize_*`、`apply_signing`、`write_release_manifest`、`parse_args`/`run`/`main`），默认无参调用仍等价于原 Windows 便携构建，不破坏 `npm run package` 的 `prepackage`。
- `apps/desktop/shell/policy.cjs` 新增纯函数 `outgoingHeadersAllowed`/`requestAllowed` 并导出，`main.cjs` 在 `restrictSession` 内接 `onBeforeSendHeaders`；服务端 `_validate_host`/`_validate_origin`/CSP 保持不变。
- 不引入任何第三方依赖；更新验签用标准库实现；默认安全（验签/校验和/来源任一失败即拒绝安装）；产物清单随发布分发，不写入运行时 SQLite。
- **未实测项**：Windows 环境无法真实签名 macOS（codesign）、公证（notarytool）或构建 Linux 包；三平台干净机安装/卸载、自动更新真机验签为 opt-in/人工验收项，已在文档中如实标注。

## 验证

- `tests/test_update_verifier.py`：合法安装、校验和不符 `UPDATE_CHECKSUM_MISMATCH`、篡改包体、签名无效/缺签名 `UPDATE_SIGNATURE_INVALID`、来源白名单 `UPDATE_SOURCE_UNTRUSTED`、无密钥拒装、`check_for_update` 静默降级不抛异常。
- `tests/test_checksums_script.py`：`ReleaseArtifact.to_dict` 状态标注、`parse_args` 参数解析、`sign_windows`/`sign_macos`/`notarize_macos` 在 mock 工具链缺失时返回 `signed=false`/`notarized=false`、`write_release_manifest` 同时产出 JSON 与 `SHA256SUMS`、非目标平台 `build_macos`/`build_linux` 明确 `BuildError`（不假装成功）。
- `tests/test_desktop_shell.py`：服务端对伪造 `Host`/跨站 `Origin`（含 `PUT`/`DELETE`）一律 403、CSP/`X-Frame-Options`/`Permissions-Policy` 严格，壳不绕过服务端策略；`apps/desktop/shell/test/policy.test.cjs`：`outgoingHeadersAllowed` 拒绝伪造来源的写请求。
- 三平台干净机安装/卸载（卸载后无残留进程/服务/数据）与自动更新真机验签为 opt-in/人工验收项（默认跳过）。