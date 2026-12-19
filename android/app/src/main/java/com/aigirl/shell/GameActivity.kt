package com.aigirl.shell

import android.content.pm.ActivityInfo
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.widget.FrameLayout
import android.widget.ImageView
import androidx.activity.OnBackPressedCallback
import org.godotengine.godot.GodotActivity

/**
 * 游戏 Activity：Godot AAR 全屏承载（GodotActivity 内部自建 GodotFragment）。
 *
 * 手机壳加载独立工程产物 `shell_mobile.pck`（godot-mobile，720×1280 竖屏 1:1）；
 * 桌面工程 godot-shell-src 的 pck 不进安卓包。启动参数经 GodotHost.getCommandLine() 注入：
 *   --main-pack res://shell_mobile.pck -- --theme=<light|dark|dusk> --primary=<peach|chestnut>
 *     --game=<type> --token=<token> --vol=<0..100>
 * 壳侧统一解析见 scripts/boot_args.gd。
 *
 * 朝向：手机工程只做竖屏（大厅 + 骰子桌），锁 sensorPortrait；沉浸式隐藏状态栏/导航栏，
 * 退出回 MainActivity 时由其恢复竖屏与系统栏。
 *
 * 防重入 + 机器人帧遮罩：
 *  - singleTop + godotBootstrapped 幂等标记：连点「确认开局」不叠第二个 Godot 实例；
 *  - onCreate 后在 Godot 视图上层叠品牌浅底遮罩（#F5F5F7 + 品牌图）。遮罩不靠固定延时淡出：
 *    挂 GodotHost 回调，等 onGodotMainLoopStarted()（主循环起跑、首帧可绘制）后再淡出；
 *    另设 30s 兜底超时，回调丢失也不永久卡遮罩。windowBackground 同源浅底，盖住引擎首帧前的原生背景。
 */
class GameActivity : GodotActivity() {

    companion object {
        const val EXTRA_GAME = "game"
        const val EXTRA_TOKEN = "token"
        const val EXTRA_BACKEND = "backend"
        const val EXTRA_THEME = "theme"
        const val EXTRA_PRIMARY = "primary"
        const val EXTRA_VOL = "vol"

        private const val SPLASH_FADE_MS = 200L
        /** 引擎回调兜底：30s 内 MainLoopStarted 仍没到也淡出，避免永久白屏/遮罩。 */
        private const val SPLASH_FALLBACK_MS = 30_000L
    }

    private val cmdline: MutableList<String> = mutableListOf()
    private val splashHandler = Handler(Looper.getMainLooper())

    /** 幂等守卫：singleTop 复用实例时不再走一遍 Godot 引导，防重复 change_scene / 重复连接。 */
    @Volatile
    private var godotBootstrapped = false
    private var splash: FrameLayout? = null
    private var splashDismissed = false

    override fun onCreate(savedInstanceState: Bundle?) {
        if (godotBootstrapped) {
            super.onCreate(savedInstanceState)
            return
        }
        godotBootstrapped = true

        val game = intent.getStringExtra(EXTRA_GAME) ?: ""
        val token = intent.getStringExtra(EXTRA_TOKEN) ?: ""
        val theme = intent.getStringExtra(EXTRA_THEME) ?: "light"
        val primary = intent.getStringExtra(EXTRA_PRIMARY) ?: "peach"
        val vol = intent.getStringExtra(EXTRA_VOL) ?: "90"

        // 朝向在 super.onCreate 之前定：手机工程竖屏，避免先按 manifest 横屏旋转一帧。
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT

        cmdline.apply {
            add("--main-pack")
            add("res://shell_mobile.pck")
            add("--")
            add("--theme=$theme")
            add("--primary=$primary")
            if (game.isNotEmpty()) add("--game=$game")
            if (token.isNotEmpty()) add("--token=$token")
            add("--vol=$vol")
        }

        super.onCreate(savedInstanceState)
        applyImmersive()
        showSplash()

        // 返回键：Godot 已就绪 → 交基类 GodotFragment.onBackPressed() 路由（Esc → 壳 ui_escape_shell
        // 消费浮层/牌桌返回）；Godot 未就绪 → finish() 退回主 Activity（兜底）。
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                val g = godot
                if (g == null || !g.isInitialized()) {
                    finish()
                }
            }
        })
    }

    override fun onNewIntent(intent: android.content.Intent) {
        // singleTop 复用实例：重复拉起不重建 Godot，新 extras 忽略（同局游戏不热切换类型）。
        super.onNewIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        applyImmersive()
    }

    /** 品牌遮罩层：叠在 Godot 视图之上，浅底 + 居中品牌图；等主循环起跑（或 30s 兜底）后淡出移除。 */
    private fun showSplash() {
        val content = findViewById<FrameLayout>(android.R.id.content) ?: return
        val mask = FrameLayout(this)
        mask.setBackgroundColor(0xFFF5F5F7.toInt())
        val brand = ImageView(this)
        brand.setImageResource(R.drawable.brand)
        val size = dp(120)
        val lp = FrameLayout.LayoutParams(size, size, Gravity.CENTER)
        mask.addView(brand, lp)
        content.addView(mask)
        splash = mask

        // 兜底：引擎回调丢失时 30s 后也淡出，不永久卡遮罩。
        splashHandler.postDelayed({ dismissSplash() }, SPLASH_FALLBACK_MS)
    }

    /** 淡出并移除遮罩；幂等，回调与兜底定时器谁先到都只执行一次。 */
    private fun dismissSplash() {
        if (splashDismissed) return
        splashDismissed = true
        val m = splash ?: return
        splash = null
        m.animate().alpha(0f).setDuration(SPLASH_FADE_MS)
            .withEndAction {
                (m.parent as? android.view.ViewGroup)?.removeView(m)
            }
    }

    override fun onGodotSetupCompleted() {
        super.onGodotSetupCompleted()
        // 引擎 setup 完成但主循环尚未起跑：遮罩继续保持，等 MainLoopStarted（或 30s 兜底）。
    }

    override fun onGodotMainLoopStarted() {
        super.onGodotMainLoopStarted()
        // 主循环起跑、首帧可绘制：此时再撤掉品牌遮罩，避免底层机器人 splash 裸露。
        splashHandler.post { dismissSplash() }
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    /** 沉浸式：隐藏状态栏 + 导航栏，手势可拖到屏幕边缘；返回上一级系统时自动恢复。 */
    private fun applyImmersive() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.let {
                it.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                it.systemBarsBehavior =
                    android.view.WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = (
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                    or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    or View.SYSTEM_UI_FLAG_FULLSCREEN
                    or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                )
        }
    }

    override fun getCommandLine(): MutableList<String> = cmdline
}
