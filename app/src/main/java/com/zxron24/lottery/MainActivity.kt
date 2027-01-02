package com.zxron24.lottery

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.graphics.Typeface
import android.provider.OpenableColumns
import android.view.Gravity
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.Executors
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

class MainActivity : Activity() {
    private lateinit var output: TextView
    @Volatile private var service: com.chaquo.python.PyObject? = null
    private val serviceExecutor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "lottery-python-service").apply { isDaemon = true }
    }
    private val pickFileRequest = 3107
    private val createBackupRequest = 3108
    private val restoreBackupRequest = 3109

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 28, 24, 24)
        }
        val heading = TextView(this).apply {
            text = "澳门六合彩智能分析系统\nV3.3.3 Android版"
            textSize = 22f
            typeface = Typeface.DEFAULT_BOLD
            setPadding(0, 0, 0, 20)
        }
        root.addView(heading)
        addButton(root, "导入开奖数据（CSV / JSON）") { chooseImportFile() }
        addButton(root, "导出完整数据备份") { createBackupFile() }
        addButton(root, "恢复完整数据备份") { chooseRestoreBackupFile() }
        addButton(root, "立即联网同步开奖") { syncRemote() }
        addButton(root, "机器学习模型状态") { showModelStatus() }
        addButton(root, "机器人学习状态") { showLearningStatus() }
        addButton(root, "自动检验上期预测") { showPredictionAudit() }
        addButton(root, "生成下一期六肖十二码") { showNextPrediction() }
        addButton(root, "数据状态") { showStatus() }
        addButton(root, "数据检查") { showValidation() }
        addButton(root, "最近开奖记录") { showRecent() }
        addButton(root, "统计分析") { showStatistics() }
        output = TextView(this).apply {
            textSize = 15f
            setTextIsSelectable(true)
            setPadding(0, 16, 0, 18)
        }
        root.addView(output)
        setContentView(ScrollView(this).apply { addView(root) })
        output.text = "正在启动Python分析引擎并检查本地数据，请稍候……"
        serviceExecutor.execute {
            try {
                if (!Python.isStarted()) Python.start(AndroidPlatform(this))
                service = Python.getInstance().getModule("service")
                service?.callAttr("initialize", filesDir.absolutePath)
                runOnUiThread {
                    showStatus()
                    syncRemote(silent = true)
                }
            } catch (e: Exception) {
                runOnUiThread { showFatalError(e) }
            }
        }
    }

    private fun syncRemote(silent: Boolean = false) {
        if (!silent) output.text = "正在连接开奖数据源，请稍候……"
        serviceExecutor.execute {
            val result = try {
                service?.callAttr("sync_json")?.toString() ?: "服务未启动"
            } catch (e: Exception) {
                "联网同步异常：" + e.toString()
            }
            runOnUiThread {
                val display = try {
                    val data = org.json.JSONObject(result)
                    if (!data.optBoolean("ok")) {
                        "联网同步失败\n" + data.optString("message", result)
                    } else {
                        buildString {
                            append("联网开奖同步与预测闭环\n")
                            append("同步状态：成功\n")
                            append("本次新增：").append(data.optInt("added")).append(" 期\n")
                            append("本地累计：").append(data.optInt("total")).append(" 期\n")
                            append("最新期号：").append(data.optLong("latest_issue")).append("\n")
                            append("远程记录：").append(data.optInt("remote_records")).append(" 条\n")
                            append("数据源：").append(data.optString("source")).append("\n")
                            append("数据源地址：").append(data.optString("source_url")).append("\n")
                            append("来源 SHA-256：").append(data.optString("source_sha256")).append("\n")
                            val historyAudit = data.optJSONObject("history_audit")
                            if (historyAudit != null) {
                                append("\n历史交叉核验：\n")
                                append("重叠日期：").append(historyAudit.optInt("overlap_dates"))
                                    .append("；号码一致：").append(historyAudit.optInt("matched_records"))
                                    .append("；号码冲突：").append(historyAudit.optInt("number_conflict_count"))
                                    .append("；期号不一致：").append(historyAudit.optInt("issue_mismatch_count")).append("\n")
                                append("本地单边日期：").append(historyAudit.optInt("local_only_date_count"))
                                    .append("；远程单边日期：").append(historyAudit.optInt("remote_only_date_count")).append("\n")
                            }
                            append("隔离冲突记录：").append(data.optInt("conflicts")).append(" 条\n")
                            val issueGaps = data.optJSONArray("issue_gaps")
                            if (issueGaps == null) {
                                append("期号连续性：未检查\\n")
                            } else if (issueGaps.length() > 0) {
                                append("期号连续性警告：全部历史中有").append(issueGaps.length())
                                    .append("处缺口或异常；未补造缺失开奖，请核对数据。\\n")
                                for (i in 0 until minOf(issueGaps.length(), 20)) {
                                    val gap = issueGaps.optJSONObject(i) ?: continue
                                    if (gap.has("reason")) {
                                        append("异常期号 ").append(gap.optLong("actual_issue"))
                                            .append("：").append(gap.optString("reason")).append("\\n")
                                    } else {
                                        append("缺口：应有 ").append(gap.optLong("expected_issue"))
                                            .append("，实际出现 ").append(gap.optLong("actual_issue"))
                                            .append("，缺 ").append(gap.optInt("missing_count")).append(" 期\\n")
                                    }
                                }
                                if (issueGaps.length() > 20) append("其余缺口未逐条显示。\\n")
                            } else {
                                append("期号连续性：未发现缺口\\n")
                            }
                            val audit = data.optJSONObject("audit")
                            if (audit != null) {
                                append("\n预测开奖核对：\n")
                                append("已核对：").append(audit.optInt("checked")).append(" 期；十二码命中：")
                                    .append(audit.optInt("number_hit_count")).append(" 期；六肖命中：")
                                    .append(audit.optInt("zodiac_hit_count")).append(" 期（生肖有效核对 ")
                                    .append(audit.optInt("zodiac_checked_count")).append(" 期）\n")
                            }
                            val prediction = data.optJSONObject("prediction")
                            if (prediction != null) {
                                append("\n下一期预测：\n")
                                if (prediction.optBoolean("ok")) {
                                    append(if (prediction.optBoolean("generated")) "本次新生成并保存" else "已有预测记录，未覆盖")
                                        .append("；目标期号：").append(prediction.optLong("issue")).append("\n")
                                    append("十二码：")
                                    val numbers = prediction.optJSONArray("numbers")
                                    if (numbers != null) for (i in 0 until numbers.length()) {
                                        append(String.format(java.util.Locale.US, "%02d ", numbers.optInt(i)))
                                    }
                                    append("\n六肖：")
                                    val zodiacs = prediction.optJSONArray("zodiacs")
                                    if (zodiacs != null) for (i in 0 until zodiacs.length()) {
                                        append(zodiacs.optString(i)).append(if (i == zodiacs.length() - 1) "" else "、")
                                    }
                                    append("\n")
                                } else {
                                    append("本次未生成：").append(prediction.optString("message")).append("\n")
                                }
                            }
                            append("\n").append(data.optString("message"))
                            append("\n\n预测内容为统计模型候选，不代表中奖保证。")
                            append("\n数据仍保存在本应用私有目录。")
                        }
                    }
                } catch (e: Exception) {
                    "联网同步结果\n$result\n\n数据仍保存在本应用私有目录。"
                }
                output.text = display
            }
        }
    }

    private fun showModelStatus() {
        output.text = "机器学习模型运行状态\n正在训练并检查四种模型，请稍候……"
        Thread {
            val result = try { service?.callAttr("model_status_json")?.toString() ?: "服务未启动" }
                catch (e: Exception) { e.toString() }
            runOnUiThread { output.text = "机器学习模型状态\n$result" }
        }.start()
    }

    private fun showLearningStatus() {
        output.text = "正在读取学习报告状态……"
        Thread {
            val result = try { service?.callAttr("learning_status_json")?.toString() ?: "服务未启动" }
                catch (e: Exception) { e.toString() }
            val blindMessage = try {
                org.json.JSONObject(result).optJSONObject("blind_experiment")?.optString("message")
                    ?.takeIf { it.isNotBlank() }
            } catch (_: Exception) { null }
            val display = buildString {
                append("机器人学习状态\n")
                append(result)
                if (blindMessage != null) append("\n\n盲测实验状态：\n").append(blindMessage)
                append("\n\n候选权重不会未经评估和人工批准自动替换正式权重。")
            }
            runOnUiThread { output.text = display }
        }.start()
    }

    private fun addButton(parent: LinearLayout, label: String, action: () -> Unit) {
        val button = Button(this).apply {
            text = label
            isAllCaps = false
            gravity = Gravity.CENTER
            setOnClickListener { action() }
        }
        parent.addView(button, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = 8 })
    }

    private fun chooseImportFile() {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "*/*"
            putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("text/csv", "text/comma-separated-values",
                "application/json", "text/plain", "application/zip", "application/x-zip-compressed"))
        }
        startActivityForResult(intent, pickFileRequest)
    }

    @Deprecated("Deprecated in Android API; retained for broad device compatibility")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (resultCode != RESULT_OK) return
        val uri: Uri = data?.data ?: run {
            output.text = "未取得所选文件。"
            return
        }
        when (requestCode) {
            pickFileRequest -> importSelectedFile(uri)
            createBackupRequest -> saveBackupToUri(uri)
            restoreBackupRequest -> restoreBackupFile(uri)
        }
    }

    private fun createBackupFile() {
        val intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "application/zip"
            putExtra(Intent.EXTRA_TITLE, "lottery-v3333-full-backup.zip")
        }
        startActivityForResult(intent, createBackupRequest)
    }

    private fun saveBackupToUri(uri: Uri) {
        output.text = "正在生成完整数据备份，请稍候……"
        Thread {
            var temp: File? = null
            val message = try {
                temp = File.createTempFile("lottery-export-", ".zip", cacheDir)
                val raw = service?.callAttr("export_backup_file_json", temp.absolutePath)?.toString()
                    ?: throw IllegalStateException("备份服务未启动")
                val result = org.json.JSONObject(raw)
                if (!result.optBoolean("ok")) {
                    throw IllegalStateException(result.optString("message", "备份生成失败"))
                }
                val expectedSize = temp.length()
                if (expectedSize <= 0L || expectedSize > 100L * 1024 * 1024) {
                    throw IllegalStateException("备份文件大小异常或超过100MB限制")
                }
                var copied = 0L
                val destination = contentResolver.openOutputStream(uri)
                    ?: throw IllegalStateException("无法写入所选备份位置")
                temp.inputStream().use { source ->
                    destination.use { target ->
                        val buffer = ByteArray(64 * 1024)
                        while (true) {
                            val count = source.read(buffer)
                            if (count < 0) break
                            copied += count
                            if (copied > 100L * 1024 * 1024) {
                                throw IllegalStateException("备份文件超过100MB限制")
                            }
                            target.write(buffer, 0, count)
                        }
                    }
                }
                if (copied != expectedSize) {
                    throw IllegalStateException("备份写入不完整，请重新导出")
                }
                "完整备份导出成功：${copied} 字节，${result.optInt("file_count")} 个文件。请妥善保存备份文件。"
            } catch (e: Exception) {
                "备份导出失败：${e}"
            } finally {
                temp?.delete()
            }
            runOnUiThread { output.text = message }
        }.start()
    }

    private fun chooseRestoreBackupFile() {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "application/zip"
        }
        startActivityForResult(intent, restoreBackupRequest)
    }

    private fun restoreBackupFile(uri: Uri) {
        AlertDialog.Builder(this)
            .setTitle("确认恢复完整备份")
            .setMessage("完整备份会覆盖备份中包含的本地文件；当前版本生成的 Pydroid 旧版归档包只会独立归档，不会覆盖现用历史、预测记录或正式权重。注意：早期版本生成的迁移 ZIP 可能使用完整备份格式，导入会覆盖本地文件，请勿使用；请用当前迁移脚本重新生成归档包。建议先导出当前完整备份。系统会自动识别格式。是否继续？")
            .setNegativeButton("取消", null)
            .setPositiveButton("恢复") { _, _ -> performBackupRestore(uri) }
            .show()
    }

    private fun copyUriToBoundedTempFile(uri: Uri, maxBytes: Long): File {
        val temp = File.createTempFile("lottery-restore-", ".zip", cacheDir)
        try {
            val input = contentResolver.openInputStream(uri)
                ?: throw IllegalStateException("无法读取备份文件")
            input.use { source ->
                FileOutputStream(temp).use { target ->
                    val buffer = ByteArray(8192)
                    var total = 0L
                    while (true) {
                        val count = source.read(buffer)
                        if (count < 0) break
                        if (total + count > maxBytes) {
                            throw IllegalArgumentException("备份文件超过100MB限制")
                        }
                        target.write(buffer, 0, count)
                        total += count
                    }
                }
            }
            return temp
        } catch (e: Exception) {
            temp.delete()
            throw e
        }
    }

    private fun readUriBounded(uri: Uri, maxBytes: Int): ByteArray {
        val output = ByteArrayOutputStream()
        val input = contentResolver.openInputStream(uri)
            ?: throw IllegalStateException("无法读取所选文件")
        input.use { source ->
            val buffer = ByteArray(8192)
            var total = 0
            while (true) {
                val count = source.read(buffer)
                if (count < 0) break
                if (total > maxBytes - count) {
                    throw IllegalArgumentException("文件超过10MB，请拆分后导入。")
                }
                output.write(buffer, 0, count)
                total += count
            }
        }
        return output.toByteArray()
    }

    private fun performBackupRestore(uri: Uri) {
        output.text = "正在验证并恢复备份，请勿关闭应用……"
        Thread {
            var temp: File? = null
            val message = try {
                temp = copyUriToBoundedTempFile(uri, 100L * 1024 * 1024)
                val raw = service?.callAttr("restore_backup_file_json", temp.absolutePath)?.toString()
                    ?: throw IllegalStateException("恢复服务未启动")
                val result = org.json.JSONObject(raw)
                if (result.optBoolean("legacy")) {
                    result.optString("message", "旧版数据已独立归档；现用数据未覆盖。")
                } else if (result.optBoolean("ok")) {
                    "完整备份恢复成功：${result.optInt("restored_files")} 个文件。请检查数据状态。"
                } else {
                    "备份恢复失败：${result.optString("message")}"
                }
            } catch (e: Exception) {
                "备份恢复失败：${e}。原有数据已尽力保护。"
            } finally {
                temp?.delete()
            }
            runOnUiThread { output.text = message }
        }.start()
    }

    private fun importSelectedFile(uri: Uri) {
        output.text = "正在读取并检查导入文件，请稍候……"
        Thread {
            val message = try {
                val fileName = contentResolver.query(uri, null, null, null, null)?.use { cursor ->
                    val column = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (cursor.moveToFirst() && column >= 0) cursor.getString(column) else "history.csv"
                } ?: "history.csv"
                if (fileName.lowercase().endsWith(".zip")) {
                    runOnUiThread { restoreBackupFile(uri) }
                    return@Thread
                }
                val bytes = readUriBounded(uri, 10 * 1024 * 1024)
                val content = String(bytes, Charsets.UTF_8)
                val raw = service?.callAttr("import_json", content, fileName)?.toString()
                    ?: throw IllegalStateException("服务未启动")
                val result = org.json.JSONObject(raw)
                if (result.optBoolean("ok")) {
                    "开奖数据导入结果\n$raw\n\n可点击“数据状态”查看导入后的总期数。"
                } else {
                    "导入未完成\n" + result.optString("message", raw) + "\n原有历史数据未被覆盖。"
                }
            } catch (e: Exception) {
                "导入失败：\n$e\n原有数据未被覆盖。"
            }
            runOnUiThread { output.text = message }
        }.start()
    }


    private fun showPredictionAudit() {
        output.text = "正在核对已开奖期的历史预测……"
        Thread {
            val raw = try { service?.callAttr("audit_predictions_json")?.toString() ?: "{}" }
                catch (e: Exception) { "{}" }
            runOnUiThread {
                try {
                    val data = org.json.JSONObject(raw)
                    val text = StringBuilder("历史预测自动检验\n")
                    text.append("已核对：").append(data.optInt("checked")).append(" 期\n")
                    text.append("无效预测记录：").append(data.optInt("invalid_prediction_count")).append(" 条；重复期号：")
                        .append(data.optInt("duplicate_issue_count")).append(" 期（已排除）\n")
                    text.append("十二码命中：").append(data.optInt("number_hit_count"))
                        .append(" 期；命中率：").append(if (data.isNull("number_hit_rate")) "暂无" else data.optDouble("number_hit_rate").toString() + "%").append("\n")
                    text.append("六肖命中：").append(data.optInt("zodiac_hit_count"))
                        .append(" 期；有效生肖核对：").append(data.optInt("zodiac_checked_count"))
                        .append(" 期；缺少开奖日期无法判断：").append(data.optInt("zodiac_unavailable_count"))
                        .append(" 期；命中率：").append(if (data.isNull("zodiac_hit_rate")) "暂无" else data.optDouble("zodiac_hit_rate").toString() + "%").append("\n\n")
                    text.append(data.optString("message")).append("\n\n最近核对记录：\n")
                    val arr = data.optJSONArray("latest")
                    if (arr != null) for (i in 0 until arr.length()) {
                        val item = arr.getJSONObject(i)
                        text.append("第").append(item.optLong("issue")).append("期：特码 ")
                            .append(item.optInt("actual_special")).append("；十二码命中 ")
                            .append(if (item.optBoolean("number_hit")) "是" else "否")
                            .append("；六肖命中 ").append(if (item.isNull("zodiac_hit")) "无法判断（缺开奖日期）" else if (item.optBoolean("zodiac_hit")) "是" else "否").append("\n")
                    }
                    text.append("\n说明：十二码只按特码核对；六肖按特码对应生肖核对。")
                    output.text = text.toString()
                } catch (e: Exception) { output.text = "预测检验读取失败：$e\n$raw" }
            }
        }.start()
    }

    private fun showNextPrediction() {
        output.text = "正在计算下一期六肖十二码，请稍候……"
        Thread {
            val raw = try { service?.callAttr("prediction_json")?.toString() ?: "{}" }
                catch (e: Exception) { "{}" }
            runOnUiThread {
                try {
                    val data = org.json.JSONObject(raw)
                    val text = StringBuilder("下一期预测候选\n")
                    text.append("目标期号：").append(data.optLong("issue")).append("\n")
                    text.append("预计开奖：").append(data.optString("date")).append("\n\n")
                    text.append("十二码：")
                    val nums = data.optJSONArray("numbers")
                    if (nums != null) for (i in 0 until nums.length()) text.append(String.format(java.util.Locale.US, "%02d ", nums.optInt(i)))
                    text.append("\n\n六肖：")
                    val zs = data.optJSONArray("zodiacs")
                    if (zs != null) for (i in 0 until zs.length()) text.append(zs.optString(i)).append("、")
                    text.append("\n\n模型：").append(data.optString("model"))
                    text.append("\n\n").append(data.optString("message"))
                    text.append("\n注意：这是统计模型候选，不代表中奖保证。")
                    output.text = text.toString()
                } catch (e: Exception) { output.text = "预测生成失败：$e\n$raw" }
            }
        }.start()
    }

    private fun showStatus() {
        output.text = "正在读取数据状态……"
        serviceExecutor.execute {
            val result = try {
                service?.callAttr("status_json")?.toString() ?: "服务未启动"
            } catch (e: Exception) {
                "数据状态读取失败：$e"
            }
            runOnUiThread {
                output.text = "数据状态\n$result\n\n数据保存在本应用私有目录，不会上传到公开仓库。"
            }
        }
    }

    private fun showValidation() {
        output.text = "正在检查历史开奖数据……"
        serviceExecutor.execute {
            val result = try {
                val data = org.json.JSONObject(service?.callAttr("validation_json")?.toString() ?: "{}")
                val missing = data.optInt("missing_issue_count")
                val errors = data.optInt("date_error_count")
                val rule = data.optString("checked_rule")
                val missingList = data.optJSONArray("missing_issues")
                val errorList = data.optJSONArray("date_errors")
                val text = StringBuilder()
                text.append("数据检查报告\\n")
                text.append("历史记录：").append(data.optInt("records")).append(" 期\\n")
                text.append("日期/期号格式错误：").append(errors).append(" 条\\n")
                text.append("期号中间缺号：").append(missing).append(" 期\\n\\n")
                text.append("检查口径：").append(rule).append("\\n\\n")
                if (missing > 0 && missingList != null) {
                    text.append("缺号示例：\\n")
                    for (i in 0 until minOf(missingList.length(), 30)) text.append(missingList.opt(i)).append("  ")
                    text.append("\\n\\n")
                }
                if (errors > 0 && errorList != null) {
                    text.append("异常示例：\\n")
                    for (i in 0 until minOf(errorList.length(), 20)) text.append(errorList.opt(i)).append("\\n")
                }
                text.append("\\n结论：").append(data.optString("message"))
                text.toString()
            } catch (e: Exception) {
                "数据检查读取失败：$e"
            }
            runOnUiThread { output.text = result }
        }
    }

    private fun showRecent() {
        output.text = "正在读取最近开奖记录……"
        serviceExecutor.execute {
            val result = try {
                service?.callAttr("recent_json", 30)?.toString() ?: "服务未启动"
            } catch (e: Exception) {
                "最近开奖记录读取失败：$e"
            }
            runOnUiThread { output.text = "最近开奖记录（最多30期）\\n$result" }
        }
    }

    private fun showStatistics() {
        output.text = "正在计算特码统计分析……"
        serviceExecutor.execute {
            val result = try {
                val data = org.json.JSONObject(service?.callAttr("statistics_json")?.toString() ?: "{}")
                val text = StringBuilder()
                text.append("特码统计分析报告\\n")
                text.append("样本：").append(data.optInt("records")).append(" 期\\n")
                text.append("统计范围：").append(data.optString("scope")).append("\\n")
                text.append(data.optString("theoretical_model")).append("\\n")
                text.append("单号理论期望次数：").append(data.optDouble("expected_count_per_number")).append("\\n")
                text.append("12码随机命中参考：").append(data.optDouble("random_12_pick_reference_percent")).append("%\\n\\n")
                fun appendRows(title: String, key: String, mode: Int) {
                    text.append(title).append("\\n")
                    val arr = data.optJSONArray(key) ?: return
                    for (i in 0 until arr.length()) {
                        val item = arr.getJSONObject(i)
                        text.append(String.format(java.util.Locale.US, "%02d号  ", item.optInt("number")))
                        when (mode) {
                            0 -> text.append(item.optInt("count")).append("次  ")
                                .append(item.optDouble("percent")).append("%  理论差值 ")
                                .append(item.optDouble("difference_from_expected"))
                            1 -> text.append("遗漏 ").append(item.optInt("gap")).append(" 期")
                        }
                        text.append("\\n")
                    }
                    text.append("\\n")
                }
                appendRows("出现次数 TOP12（高频）", "frequency_top12", 0)
                appendRows("当前遗漏 TOP12", "omission_top12", 1)
                appendRows("出现次数 BOTTOM12（低频）", "frequency_bottom12", 0)
                text.append("统计口径与解释：\\n")
                val notes = data.optJSONArray("interpretation")
                if (notes != null) for (i in 0 until notes.length()) text.append("• ").append(notes.optString(i)).append("\\n")
                text.toString()
            } catch (e: Exception) {
                "统计分析读取失败：$e"
            }
            runOnUiThread { output.text = result }
        }
    }

    private fun showFatalError(error: Exception) {
        val message = TextView(this).apply {
            text = "应用初始化失败：\n" + error.toString()
            textSize = 16f
            setPadding(24, 32, 24, 24)
        }
        setContentView(ScrollView(this).apply { addView(message) })
    }
}
