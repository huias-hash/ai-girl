package com.aigirl.shell

import android.webkit.JavascriptInterface
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 安卓 JS 桥（定案 §14-10 / §8.3）：只暴露 showGame / hideGame / notifyProactive。
 * 不提供 setZoom / openGameWindow / onWinChrome / setWindowTheme；不注入 data-platform / data-material。
 *
 * P4 通知：notifyProactive 由主界面 WebView 收到 WS `proactive_push` 后调用；
 * 前台/后台判定与系统通知弹不弹由 MainActivity 收口（前台只闪未读角标）。
 *
 * 版本桥（0.2.0）：appVersion / appVersionCode / appBuildTime / appPckTime / appMeta 四字段真值，
 * 不写死版本串；versionName/versionCode 取自 PackageManager，buildTime 取 APK 本体 mtime，
 * pckTime 取打进包那份 assets/shell_mobile.pck 的 mtime（Gradle 写入 app_build_meta.json）。
 */
class Bridge(private val activity: MainActivity) {

    @JavascriptInterface
    fun showGame(gameType: String?) {
        activity.runOnUiThread { activity.openGame(gameType ?: "") }
    }

    @JavascriptInterface
    fun hideGame() {
        activity.runOnUiThread { activity.closeGame() }
    }

    /**
     * 主动消息通知入口（P4）。
     * @param title 通知标题（后端 persona 名 / 高优加“·提醒”）
     * @param body  消息正文
     * @param notifKey 去重键（action:event_id），同一条主动不弹两次
     * @param action 主动动作类型（greet/comfort/todo_remind/...，保留位）
     * @param messageId 对应消息行 id（通知点击回跳该条；空串 = 无）
     */
    @JavascriptInterface
    fun notifyProactive(title: String?, body: String?, notifKey: String?,
                        action: String?, messageId: String?) {
        activity.runOnUiThread {
            activity.onProactiveNotification(
                title ?: "", body ?: "", notifKey ?: "", action ?: "", messageId ?: "")
        }
    }

    // ------------------------------------------------------------------
    // 版本桥：versionName | versionCode | buildTime | pckTime 四真值
    // ------------------------------------------------------------------

    private fun packageInfo() =
        activity.packageManager.getPackageInfo(activity.packageName, 0)

    /** versionName（如 0.2.0-20261211）。 */
    @JavascriptInterface
    fun appVersion(): String =
        packageInfo().versionName ?: "unknown"

    /** versionCode（long）。 */
    @JavascriptInterface
    fun appVersionCode(): Long {
        val pi = packageInfo()
        return if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.P) {
            pi.longVersionCode
        } else {
            @Suppress("DEPRECATION") pi.versionCode.toLong()
        }
    }

    /** 构建时间：APK 本体文件 mtime（yyyy-MM-dd HH:mm:ss），取不到回 "—"。 */
    @JavascriptInterface
    fun appBuildTime(): String {
        val ms = try {
            File(activity.applicationInfo.sourceDir).lastModified()
        } catch (_: Exception) { 0L }
        return if (ms > 0) fmtDate(ms) else "—"
    }

    /** pck 时间：打进包那份 assets/shell_mobile.pck 的 mtime（Gradle 落盘 meta）。 */
    @JavascriptInterface
    fun appPckTime(): String = readPckTime()

    /** 组合串：versionName|versionCode|buildTime|pckTime。 */
    @JavascriptInterface
    fun appMeta(): String =
        "${appVersion()}|${appVersionCode()}|${appBuildTime()}|${appPckTime()}"

    private fun readPckTime(): String = try {
        activity.assets.open("app_build_meta.json").bufferedReader().use {
            JSONObject(it.readText()).optString("pckTime", "—")
        }
    } catch (_: Exception) {
        "—"
    }

    private fun fmtDate(ms: Long): String =
        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault()).format(Date(ms))
}
