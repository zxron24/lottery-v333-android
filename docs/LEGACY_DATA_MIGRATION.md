# 从 Pydroid 旧版迁移到 V3.3.3 Android 新版

**原则：不卸载旧 APP、不清除 Pydroid 数据、不手工移动或覆盖原始数据。**

新版使用独立包名 `com.zxron24.lottery.v3333`，可与旧版并行安装。由于旧 APK 的签名私钥没有找到，不能把新版当作旧版的原位升级。

## 第一步：在 Pydroid 中只读导出

1. 保留旧版 Pydroid 和原有数据。
2. 下载仓库脚本：
   https://raw.githubusercontent.com/zxron24/lottery-v333-android/main/app/src/main/python/legacy_migration.py
3. 在 Pydroid 中打开并运行该脚本。默认读取：
   `/data/user/0/ru.iiec.pydroid3/files`
4. 默认输出：
   `/storage/emulated/0/Download/lottery-v3333-migration.zip`
5. 如果 Android 提示存储权限，请只授予 Pydroid 完成导出所需的文件访问权限。若默认目录不可写，可在脚本运行配置中指定可写输出目录：
   `--output /storage/emulated/0/Download/lottery-v3333-migration.zip`
6. 看到 `ok: true` 后，确认 ZIP 文件存在且大小大于 0。不要删除源数据。

脚本会检查历史开奖记录格式、号码范围、每期号码重复和期号重复，并检查可识别 JSON 文件。检查不通过会停止导出，不生成迁移包。脚本不会修改源文件。

## 第二步：安装新版并先备份

1. 仅在固定签名 APK 完成构建后安装新版。
2. 旧版保持原样，不要卸载。
3. 打开新版，先点击“导出完整数据备份”，保存新版当前状态。
4. 再点击“恢复完整数据备份”，选择 `lottery-v3333-migration.zip` 并确认。

## 第三步：逐项核对

恢复完成后，在新版检查：

- 历史开奖总期数及最新期号；
- 最近开奖记录与旧版一致；
- 历史预测记录数量及目标期号；
- 正式权重文件可读取，模型状态正常；
- 研究报告、候选权重和盲测台账等可识别文件仍在；
- 数据检查无新增错误。

**核对未完成前，不要在新版执行可能写入正式权重、盲测台账或历史记录的操作。** 如果任何数量或内容不一致，保留旧版和迁移 ZIP，先停止，不要重复恢复或清理文件。

## 迁移范围与限制

脚本识别历史、预测、系统配置、正式权重、模型报告、研究/候选权重、盲测台账，以及 `lottery_backup_v32` / `lottery_backup_v33` 目录。不同旧版本的文件名可能不同；未识别文件不会自动复制。若旧版有重要自定义文件，应先单独保存副本，再由开发者确认映射，不能随意放入迁移 ZIP。

恢复过程会校验 ZIP manifest、SHA-256、文件路径和大小后才写入；异常时尝试回滚。但它不是断电级的多文件事务，因此必须保留原始 Pydroid 数据与迁移 ZIP。
