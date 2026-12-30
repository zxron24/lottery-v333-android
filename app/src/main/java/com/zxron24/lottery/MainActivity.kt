package com.zxron24.lottery

import android.app.Activity
import android.os.Bundle
import android.widget.TextView
import com.chaquo.python.android.AndroidPlatform
import com.chaquo.python.Python

class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val status = TextView(this).apply {
            text = "正在检查 Android Python 环境…"
            textSize = 18f
            setPadding(32, 48, 32, 32)
        }
        setContentView(status)
        try {
            if (!Python.isStarted()) Python.start(AndroidPlatform(this))
            val result = Python.getInstance().getModule("smoke").callAttr("run").toString()
            status.text = result
        } catch (e: Exception) {
            status.text = "Python 环境检查失败：\n" + e.toString()
        }
    }
}
