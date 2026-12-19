plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

android {
    namespace = "com.aigirl.shell"
    compileSdk = 35
    buildToolsVersion = "35.0.0"

    defaultConfig {
        applicationId = "com.aigirl.shell"
        minSdk = 24
        targetSdk = 35
        versionCode = 12
        versionName = "0.2.10-20261213"
        // P1 只打 MuMu(x86_64) 与真机(arm64-v8a) 需要的 ABI；AAR 内含四套 .so，其余排除。
        ndk {
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
        }
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    // §1.4 Godot AAR 硬约束：隐藏目录不能被打包工具忽略，否则壳资源丢失。
    aaptOptions {
        ignoreAssetsPattern = "!.svn:!.git:!.ds_store:!*.scc:!._*"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }

    packaging {
        jniLibs {
            // Godot 经 System.loadLibrary 加载 .so，需要解压到磁盘（legacy 打包）。
            useLegacyPackaging = true
        }
    }
}

// P2 后端上机：Chaquopy 17.2 + Python 3.10。
// 机内可安装子集 = android/requirements-device.txt；完整冻结目标见
// backend/requirements-android.txt。原生扩展（sqlcipher3 / pydantic-core）走工程
// wheels/ 本地轮子（--find-links）；PyPI 走清华镜像，Chaquopy curated 索引作额外源。
chaquopy {
    defaultConfig {
        version = "3.10"
        pip {
            install("-r", "../../android/requirements-device.txt")
            options("--find-links", "../../android/wheels")
            options("--index-url", "https://pypi.tuna.tsinghua.edu.cn/simple")
            options("--extra-index-url", "https://chaquo.com/pypi-13.1/")
        }
    }
    // 后端 Python 源码随 APK 打包（backend/）。排除测试/缓存/运行时数据/本地工具目录。
    sourceSets {
        getByName("main") {
            srcDir("../../backend")
            exclude("tests/**")
            exclude("tools/**")
            exclude("data/**")
            exclude("data-test/**")
            exclude(".trash/**")
            exclude("**/__pycache__/**")
            exclude("**/*.pyc")
        }
    }
}

dependencies {
    // 与本机 Godot 4.7.2.stable 严格匹配（POM 依赖 kotlin-stdlib 2.1.21 / fragment 1.8.6）。
    implementation("org.godotengine:godot:4.7.2.stable")
    implementation("androidx.fragment:fragment:1.8.6")
    implementation("androidx.core:core:1.8.0")
    implementation("androidx.webkit:webkit:1.18.0")
}

// 前端产物同步：electron/renderer → src/main/assets/renderer（脚本可复跑，不手抄进 git）。
// 排除：game/ = 已删除的 HTML 游戏层（57MB 死重）；_bak_20261206/ = 软删除备份。
tasks.register<Sync>("syncRenderer") {
    val srcDir = rootProject.file("../electron/renderer")
    from(srcDir) {
        exclude("game/**", "_bak_20261206/**")
    }
    into(layout.projectDirectory.dir("src/main/assets/renderer").asFile)
}

// 游戏壳产物同步：godot-mobile 导出的 shell_mobile.pck → src/main/assets（打包前随 build 刷新）。
tasks.register<Sync>("syncPck") {
    from(rootProject.file("../godot-mobile/build/shell_mobile.pck"))
    into(layout.projectDirectory.dir("src/main/assets").asFile)
}

// 版本元数据落盘：pckTime 取打进包那份 assets/shell_mobile.pck 的 mtime（Gradle 侧写真值，禁常量）；
// buildTime 不在此时写（APK 尚未产出），由 Kotlin 运行时读 APK 本体 mtime 返回。
tasks.register("writeBuildMeta") {
    dependsOn("syncPck")
    doLast {
        val pckFile = layout.projectDirectory.dir("src/main/assets").file("shell_mobile.pck").asFile
        val metaFile = layout.projectDirectory.dir("src/main/assets").file("app_build_meta.json").asFile
        val pckMs = if (pckFile.exists()) pckFile.lastModified() else 0L
        val fmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault())
        val pckTime = if (pckMs > 0) fmt.format(Date(pckMs)) else "—"
        metaFile.writeText("""{"pckTime": "$pckTime", "pckMs": $pckMs}""", Charsets.UTF_8)
    }
}

tasks.named("preBuild") {
    dependsOn("syncRenderer", "syncPck", "writeBuildMeta")
}
