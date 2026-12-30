#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

ALIAS="lottery-v3333-release"
OUT_DIR="$HOME/lottery-v3333-signing"
KEYSTORE="$OUT_DIR/lottery-v3333-release.jks"
B64_FILE="$OUT_DIR/ANDROID_KEYSTORE_BASE64.txt"

if ! command -v keytool >/dev/null 2>&1; then
  echo "未找到 keytool。请先在 Termux 执行：pkg update && pkg install openjdk-17 coreutils"
  exit 1
fi

mkdir -p "$OUT_DIR"
if [ -e "$KEYSTORE" ] || [ -e "$B64_FILE" ]; then
  echo "发现已有签名文件，拒绝覆盖：$OUT_DIR"
  echo "请先备份旧文件，勿直接删除或重新生成。"
  exit 1
fi

printf "请输入新的 keystore 密码（至少 6 位）："
read -r -s STORE_PASS
printf "\n请再次输入 keystore 密码："
read -r -s STORE_PASS_CONFIRM
printf "\n请输入 key 密码（可与 keystore 密码相同）："
read -r -s KEY_PASS
printf "\n请再次输入 key 密码："
read -r -s KEY_PASS_CONFIRM
printf "\n"

if [ "$STORE_PASS" != "$STORE_PASS_CONFIRM" ] || [ "$KEY_PASS" != "$KEY_PASS_CONFIRM" ]; then
  echo "两次输入不一致，已退出。"
  exit 1
fi
if [ "${#STORE_PASS}" -lt 6 ] || [ "${#KEY_PASS}" -lt 6 ]; then
  echo "密码长度至少 6 位。"
  exit 1
fi

keytool -genkeypair -noprompt \
  -keystore "$KEYSTORE" \
  -storetype JKS \
  -storepass "$STORE_PASS" \
  -keypass "$KEY_PASS" \
  -alias "$ALIAS" \
  -dname "CN=Lottery V3333 Android Release, OU=App Signing, O=Personal, L=NA, ST=NA, C=US" \
  -keyalg RSA -keysize 3072 -validity 10000

keytool -list -keystore "$KEYSTORE" -storepass "$STORE_PASS" -alias "$ALIAS" >/dev/null
base64 -w 0 "$KEYSTORE" > "$B64_FILE"
chmod 600 "$KEYSTORE" "$B64_FILE"

echo
echo "固定签名密钥已生成并通过 keytool 校验。"
echo "Keystore: $KEYSTORE"
echo "Base64:   $B64_FILE"
echo "Alias:    $ALIAS"
echo
echo "请离线备份 JKS 文件，并妥善保存两项密码。"
echo "不要把 JKS、Base64 内容或密码发到聊天或提交到公开 GitHub 仓库。"
echo "下一步只需把 Base64 文件内容和两项密码分别填入 GitHub Actions Secrets。"
