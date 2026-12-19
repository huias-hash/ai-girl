package com.aigirl.shell

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ActivityInfo
import android.os.Build
import android.os.Bundle
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.webkit.WebSettings
import androidx.webkit.WebViewAssetLoader
import androidx.activity.OnBackPressedCallback
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.fragment.app.FragmentActivity
import android.net.Uri
import android.util.Log
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

/**
 * 主 Activity：WebView 承载 renderer 前端（第三态直连真后端）。
 * - 前端经 WebViewAssetLoader 从 assets 加载（Origin = appassets.androidplatform.net）。
 * - 桥只暴露 androidBridge.showGame / hideGame / notifyProactive（见 Bridge.kt）。
 * - 返回键：先交 JS 返回键栈 window.__androidBack() 消费，全关完再 finish。
 *
 * P4 主动消息通知：
 * - 前台（onResume 后 / onPause 前）收到主动消息 → 不弹系统通知，回调前端 `__aigirlUnread` 闪角标；
 * - 后台 → 走 NotificationManager 弹系统通知，点击回主界面并经 `__aigirlOpenMessage(id)` 定位该条。
 */
class MainActivity : FragmentActivity() {

    private lateinit var webView: WebView
    private val prefs by lazy { getSharedPreferences(PREFS, MODE_PRIVATE) }

    // 前台/后台态：onResume 置真、onPause 置假；通知是否真弹以此为准。
    @Volatile
    private var isForeground = false
    // 冷启动时点通知：页面尚未加载完，消息 id 先暂存，onPageFinished 再回跳。
    private var pendingMessageId: String? = null
    // notif_key 内存幂等：同一条主动绝不弹两次（与 Electron 主进程 shownNotifKeys 同口径）。
    private val shownNotifKeys = mutableSetOf<String>()
    // 拉起游戏防重入：openGame 后到退回主界面（onResume）前，忽略第二次拉起，防连点确认开两个实例。
    @Volatile
    private var gameLaunching = false
    // IME 底部高度（px）上次值：与上次相同不重复 evaluateJavascript。
    private var lastImeBottom = -1

    companion object {
        private const val PREFS = "aigirl"
        private const val KEY_TOKEN = "aigirl-token"
        private const val KEY_BACKEND = "backend-url"
        private const val BACKEND_PORT = 8765

        private const val CHANNEL_ID = "aigirl_proactive"
        private const val EXTRA_MESSAGE_ID = "message_id"
        private const val EXTRA_NOTIF_KEY = "notif_key"
        private const val REQUEST_NOTIF_PERMISSION = 1001
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        webView = WebView(this)
        setContentView(webView)
        setupWebView()
        startBackend()
        createNotificationChannel()
        requestNotificationPermission()
        handleLaunchIntent(intent)

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                webView.evaluateJavascript(
                    "(window.__androidBack && window.__androidBack())"
                ) { result ->
                    if (result == "true") return@evaluateJavascript
                    remove()
                    finish()
                }
            }
        })
    }

    /**
     * P2 机内后端：起 Chaquopy Python，调 `android_bootstrap.start`。
     * 完整后端不可用时引导模块自退健康桩；失败仅记日志，不拖崩主界面。
     */
    private fun startBackend() {
        try {
            if (!Python.isStarted()) {
                Python.start(AndroidPlatform(this))
            }
            val py = Python.getInstance()
            val token = prefs.getString(KEY_TOKEN, "") ?: ""
            py.getModule("android_bootstrap")
                .callAttr("start", filesDir.absolutePath, token, BACKEND_PORT)
        } catch (e: Exception) {
            Log.e("aigirl", "机内后端启动失败", e)
        }
    }

    private fun setupWebView() {
        val assetLoader = WebViewAssetLoader.Builder()
            .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(this))
            .build()

        webView.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(
                view: WebView,
                request: WebResourceRequest
            ): WebResourceResponse? {
                return assetLoader.shouldInterceptRequest(request.url)
            }

            override fun onPageFinished(view: WebView?, url: String?) {
                // 冷启动通知回跳：页面就绪后再把暂存的消息 id 交给前端定位。
                val mid = pendingMessageId
                if (mid != null) {
                    pendingMessageId = null
                    view?.evaluateJavascript(
                        "window.__aigirlOpenMessage && window.__aigirlOpenMessage('$mid')", null)
                }
                // 版本桥：页面就绪后回注 __aigirlAppVersion（versionName 真值；细节走 androidBridge）。
                val vn = try {
                    packageManager.getPackageInfo(packageName, 0).versionName ?: ""
                } catch (_: Exception) { "" }
                if (vn.isNotEmpty()) {
                    view?.evaluateJavascript(
                        "window.__aigirlAppVersion=${jsStr(vn)}", null)
                }
                // DOM 就绪后回注一次安全区 insets（监听器首次触发时样式表可能尚未解析）。
                ViewCompat.getRootWindowInsets(webView)?.let {
                    val sb = it.getInsets(WindowInsetsCompat.Type.systemBars())
                    applySafeInsets(sb.top, sb.bottom)
                    applyImeInsets(it.getInsets(WindowInsetsCompat.Type.ime()).bottom)
                }
            }
        }

        // 安全区通道：edge-to-edge 下 WebView 的 env(safe-area-inset-*) 拿不到系统 insets，
        // 由壳取 systemBars 上下 inset（px）写回 CSS 变量 --safe-top/--safe-bottom。
        // 同通道取 IME 高度兜底推给前端（visualViewport 优先，insets 补缺）。
        ViewCompat.setOnApplyWindowInsetsListener(webView) { _, insets ->
            val sb = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            applySafeInsets(sb.top, sb.bottom)
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
            applyImeInsets(ime.bottom)
            insets
        }

        // 调试包开启 WebView 远程调试，便于在壳侧排查前端链路。
        WebView.setWebContentsDebuggingEnabled(true)

        val s = webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            setSupportZoom(false)
            builtInZoomControls = false
            loadWithOverviewMode = true
            useWideViewPort = true
            allowFileAccess = false
            allowContentAccess = false
            // 页面经 AssetLoader 以 https  Origin 加载，WS/HTTP 走 ws://http:// 回环，按混合内容兼容放行。
            mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
        }

        webView.addJavascriptInterface(Bridge(this), "androidBridge")

        // P1 联调形态：地址 / 令牌存本机 prefs（二期设置面板落地后由前端写入）。
        val token = prefs.getString(KEY_TOKEN, "") ?: ""
        val url = buildString {
            append("https://appassets.androidplatform.net/assets/renderer/mobile/index.html?api=live")
            if (token.isNotEmpty()) append("&token=").append(Uri.encode(token))
        }
        webView.loadUrl(url)
    }

    /** 由桥调用：打开 Godot 游戏 Activity。防重入：游戏栈顶期间忽略第二次拉起。 */
    fun openGame(gameType: String) {
        if (gameLaunching) return
        val intent = Intent(this, GameActivity::class.java).apply {
            putExtra(GameActivity.EXTRA_GAME, gameType)
            putExtra(GameActivity.EXTRA_TOKEN, prefs.getString(KEY_TOKEN, "") ?: "")
            putExtra(GameActivity.EXTRA_BACKEND, prefs.getString(KEY_BACKEND, "") ?: "")
        }
        gameLaunching = true
        startActivity(intent)
    }

    /** 由桥调用：关闭游戏回主界面（P1 游戏返回键在 GameActivity 收尾）。 */
    fun closeGame() {
        if (!isFinishing) finish()
    }

    /** JS 字符串字面量转义（versionName 等注入串）。 */
    private fun jsStr(s: String): String {
        val esc = s.replace("\\", "\\\\").replace("'", "\\'").replace("\"", "\\\"")
        return "'$esc'"
    }

    /**
     * 安全区通道：edge-to-edge 下 WebView 的 `env(safe-area-inset-*)` 拿不到系统 insets，
     * 由壳取 systemBars 上下 inset（px）写回 CSS 变量 `--safe-top` / `--safe-bottom`。
     * 仅当加载手机套 `mobile/index.html` 时注入；其他入口（桌面套）不触碰。
     */
    private fun applySafeInsets(topPx: Int, bottomPx: Int) {
        val url = webView.url ?: return
        if (!url.contains("renderer/mobile/index.html")) return
        webView.evaluateJavascript(
            "document.documentElement.style.setProperty('--safe-top','${topPx}px');" +
            "document.documentElement.style.setProperty('--safe-bottom','${bottomPx}px');", null)
    }

    /**
     * IME 兜底通道：取输入法底部高度（px）写到 `--kb` 与 `window.__kbInsetPx`，
     * 再回调前端 `__mobileKeyboardGuard` 重算。前端 visualViewport 差值为第一优先，
     * 本通道仅在 vv 收缩不到位时兜底；高度未变化不重复注入。
     */
    private fun applyImeInsets(imeBottomPx: Int) {
        val url = webView.url ?: return
        if (!url.contains("renderer/mobile/index.html")) return
        if (imeBottomPx == lastImeBottom) return
        lastImeBottom = imeBottomPx
        webView.evaluateJavascript(
            "window.__kbInsetPx = $imeBottomPx;" +
            "document.documentElement.style.setProperty('--kb','${imeBottomPx}px');" +
            "(window.__mobileKeyboardGuard && window.__mobileKeyboardGuard());", null)
    }

    // ------------------------------------------------------------------
    // P4 主动消息通知
    // ------------------------------------------------------------------

    /** 桥入口：前台只打点角标，后台才弹系统通知。 */
    fun onProactiveNotification(title: String, body: String, notifKey: String,
                                action: String, messageId: String) {
        if (isForeground) {
            webView.evaluateJavascript("window.__aigirlUnread && window.__aigirlUnread()", null)
            return
        }
        postProactiveNotification(title, body, notifKey, messageId)
    }

    private fun postProactiveNotification(title: String, body: String,
                                           notifKey: String, messageId: String) {
        if (notifKey.isNotEmpty()) {
            if (!shownNotifKeys.add(notifKey)) return
            if (shownNotifKeys.size > 200) shownNotifKeys.clear()
        }
        // Android 13+：运行时通知权限未授 → 不弹（权限在 onCreate 引导请求）。
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) return
        }

        val intent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            if (messageId.isNotEmpty()) putExtra(EXTRA_MESSAGE_ID, messageId)
            if (notifKey.isNotEmpty()) putExtra(EXTRA_NOTIF_KEY, notifKey)
        }
        val pi = PendingIntent.getActivity(
            this, 0, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        builder.setContentTitle(title.ifEmpty { "可栗" })
            .setContentText(body)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentIntent(pi)
            .setAutoCancel(true)

        val nm = getSystemService(NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(if (notifKey.isNotEmpty()) notifKey.hashCode() else System.currentTimeMillis().toInt(),
            builder.build())
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val channel = NotificationChannel(
            CHANNEL_ID, "主动消息", NotificationManager.IMPORTANCE_DEFAULT).apply {
            description = "她主动发来的消息通知"
            setShowBadge(true)
        }
        (getSystemService(NOTIFICATION_SERVICE) as NotificationManager)
            .createNotificationChannel(channel)
    }

    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
            == PackageManager.PERMISSION_GRANTED) return
        requestPermissions(
            arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQUEST_NOTIF_PERMISSION)
    }

    private fun handleLaunchIntent(intent: Intent?) {
        val messageId = intent?.getStringExtra(EXTRA_MESSAGE_ID) ?: return
        if (messageId.isEmpty()) return
        // 页面可能还没加载完：暂存，onPageFinished 再回跳；已就绪则直接回调。
        pendingMessageId = messageId
        webView.evaluateJavascript(
            "window.__aigirlOpenMessage && window.__aigirlOpenMessage('$messageId')", null)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleLaunchIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        // 主界面（聊天/设置 WebView）锁竖屏：从横屏游戏退回时强制回到竖屏聊天，
        // 不沿用 GameActivity 留下的横屏朝向。
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
        isForeground = true
        gameLaunching = false
    }

    override fun onPause() {
        super.onPause()
        isForeground = false
    }

    override fun onDestroy() {
        webView.destroy()
        super.onDestroy()
    }
}
