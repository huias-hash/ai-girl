// 根工程：插件只在这里声明版本，app 模块 apply false。
plugins {
    id("com.android.application") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.1.21" apply false
    // Chaquopy 17.2.0（Maven Central 镜像 com.chaquo.python:gradle:17.2.0），Python 3.10。
    id("com.chaquo.python") version "17.2.0" apply false
}
