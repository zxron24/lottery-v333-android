# Android 固定签名密钥设置（首次发布）

新版 applicationId 为 `com.zxron24.lottery.v3333`，与旧版并行安装。由于旧版签名私钥无法取得，不能用旧签名覆盖旧版；不得要求用户卸载旧版或清除数据。

## 在 Android 手机上生成固定密钥

1. 安装并打开 Termux（从可信的官方发行渠道获取）。
2. 在 Termux 执行：
   ```sh
   pkg update
   pkg install openjdk-17 coreutils curl
   ```
3. 下载并运行本仓库的密钥生成脚本：
   ```sh
   curl -L https://raw.githubusercontent.com/zxron24/lottery-v333-android/main/tools/create_android_signing_key_termux.sh -o create_android_signing_key_termux.sh
   bash create_android_signing_key_termux.sh
   ```
4. 按提示输入并确认 keystore 密码与 key 密码。密码至少 6 位；建议使用密码管理器保存。
5. 脚本生成：
   - `~/lottery-v3333-signing/lottery-v3333-release.jks`
   - `~/lottery-v3333-signing/ANDROID_KEYSTORE_BASE64.txt`
6. 将 JKS 文件另存至少两个安全位置。丢失固定签名密钥会导致未来无法对同一 applicationId 发布可覆盖升级版本。

## 配置 GitHub Actions Secrets

打开仓库 Settings → Secrets and variables → Actions → New repository secret：

| Secret 名称 | 值 |
|---|---|
| `ANDROID_KEYSTORE_BASE64` | `ANDROID_KEYSTORE_BASE64.txt` 文件的完整单行内容 |
| `ANDROID_KEYSTORE_PASSWORD` | 生成时设置的 keystore 密码 |
| `ANDROID_KEY_ALIAS` | `lottery-v3333-release` |
| `ANDROID_KEY_PASSWORD` | 生成时设置的 key 密码 |

仓库 Secrets 页面：
https://github.com/zxron24/lottery-v333-android/settings/secrets/actions

不要将 JKS、Base64 密钥内容或密码发送到聊天、Issue、公开仓库或公开日志。Base64 不是加密，只是编码。

配置完成后，重新运行 Android build validation workflow。只有出现 `lottery-v3333-android-signed-release` artifact，且签名证书指纹在后续构建中保持一致，才算固定签名链路完成。

## 数据迁移安全

- 旧 APP 保持安装，不清除数据。
- Pydroid 迁移脚本必须在拥有旧数据目录权限的 Pydroid 环境运行；新版 APP 无权直接读取另一个应用的私有目录。
- 先在 Pydroid 中只读导出迁移 ZIP，再由新版 APP 的“恢复完整数据备份”导入。
- 恢复前先用新版“导出完整数据备份”保存空白/现有数据状态；不要在未确认 ZIP 文件清单和数据完整性前覆盖任何数据。
- 新版安装、恢复后，先核对历史期数、最新期号、预测记录数和正式权重，再考虑后续操作。
