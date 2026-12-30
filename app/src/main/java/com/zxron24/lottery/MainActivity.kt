package com.zxron24.lottery

import android.app.Activity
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
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

class MainActivity : Activity() {
    private lateinit var output: TextView
    private var service: com.chaquo.python.PyObject? = null
    private val pickFileRequest = 3107

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        try {
            if (!Python.isStarted()) Python.start(AndroidPlatform(this))
            service = Python.getInstance().getModule("service")
            service?.callAttr("initialize", filesDir.absolutePath)
        } catch (e: Exception) {
            showFatalError(e)
            return
        }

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
        addButton(root, "立即联网同步开奖") { syncRemote() }
        addButton(root, "机器学习模型状态") { showModelStatus() }
        addButton(root, "机器人学习状态") { showLearningStatus() }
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
        showStatus()
        syncRemote(silent = true)
    }

    private fun syncRemote(silent: Boolean = false) {
        if (!silent) output.text = "正在连接开奖数据源，请稍候……"
        Thread {
            val result = try {
                service?.callAttr("sync_json")?.toString() ?: "服务未启动"
            } catch (e: Exception) {
                "{\\"ok\\":false,\\"message\\":\\""+e.toString().replace("\\", "/")+"\\"}"
            }
            runOnUiThread {
                output.text = "联网同步结果\\n$result\\n\\n数据仍保存在本应用私有目录。"
            }
        }.start()
    }

    private fun showModelStatus() {
        output.text = "机器学习模型运行状态\\n正在训练并检查四种模型，请稍候……"
        Thread {
            val result = try { service?.callAttr("model_status_json")?.toString() ?: "服务未启动" }
                catch (e: Exception) { e.toString() }
            runOnUiThread { output.text = "机器学习模型状态\\n$result" }
        }.start()
    }

    private fun showLearningStatus() {
        output.text = "正在读取学习报告状态……"
        Thread {
            val result = try { service?.callAttr("learning_status_json")?.toString() ?: "服务未启动" }
                catch (e: Exception) { e.toString() }
            runOnUiThread { output.text = "机器人学习状态\\n$result\\n\\n候选权重不会未经评估和人工批准自动替换正式权重。" }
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
                "application/json", "text/plain"))
        }
        startActivityForResult(intent, pickFileRequest)
    }

    @Deprecated("Deprecated in Android API; retained for broad device compatibility")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != pickFileRequest || resultCode != RESULT_OK) return
        val uri: Uri = data?.data ?: run {
            output.text = "未取得所选文件。"
            return
        }
        importSelectedFile(uri)
    }

    private fun importSelectedFile(uri: Uri) {
        try {
            val fileName = contentResolver.query(uri, null, null, null, null)?.use { cursor ->
                val column = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (cursor.moveToFirst() && column >= 0) cursor.getString(column) else "history.csv"
            } ?: "history.csv"
            val bytes = contentResolver.openInputStream(uri)?.use { it.readBytes() }
                ?: throw IllegalStateException("无法读取所选文件")
            if (bytes.size > 10 * 1024 * 1024) {
                output.text = "文件超过10MB，请拆分后导入。"
                return
            }
            val content = String(bytes, Charsets.UTF_8)
            output.text = "正在检查并导入：$fileName"
            val result = service?.callAttr("import_json", content, fileName)?.toString()
                ?: "服务未启动"
            output.text = "开奖数据导入结果\n$result\n\n可点击“数据状态”查看导入后的总期数。"
        } catch (e: Exception) {
            output.text = "导入失败：\n" + e.toString() + "\n原有数据未被覆盖。"
        }
    }

    private fun showStatus() {
        output.text = "数据状态\n" + (service?.callAttr("status_json")?.toString() ?: "服务未启动") +
            "\n\n数据保存在本应用私有目录，不会上传到公开仓库。"
    }

    private fun showValidation() {
        output.text = "数据检查\n" + (service?.callAttr("validation_json")?.toString() ?: "服务未启动")
    }

    private fun showRecent() {
        output.text = "最近开奖记录（最多30期）\n" +
            (service?.callAttr("recent_json", 30)?.toString() ?: "服务未启动")
    }

    private fun showStatistics() {
        output.text = "统计分析\n" + (service?.callAttr("statistics_json")?.toString() ?: "服务未启动")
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
