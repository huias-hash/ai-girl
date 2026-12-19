package com.aigirl.shell

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import java.security.KeyStore

/**
 * Android Keystore 桥（P2 后端上机）。
 *
 * - AES/GCM/NoPadding，256 位；密钥本体留在 Android Keystore，永不导出。
 * - blob = IV(12) || GCM 密文（末 16 字节为 tag），与 Python 侧
 *   `security/providers/android_keystore.py` 的格式约定一致。
 * - 别名按域隔离：`ai-girl-config`（api_key）/ `ai-girl-dbkey`（db.key）。
 * - 供 Chaquopy Python 经 JVM 桥调用：`KeystoreBridge.protect(alias, bytes)` /
 *   `KeystoreBridge.unprotect(alias, bytes)`。静态对象方法，无实例状态。
 *
 * 桌面 DPAPI 路径不经本类；本类仅在安卓 Chaquopy 运行期被 Python 调用。
 */
object KeystoreBridge {

    private const val PROVIDER = "AndroidKeyStore"
    private const val IV_LEN = 12
    private const val TAG_BITS = 128

    private fun loadKeyStore(): KeyStore =
        KeyStore.getInstance(PROVIDER).apply { load(null) }

    private fun secretKey(alias: String): SecretKey {
        val ks = loadKeyStore()
        (ks.getKey(alias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance("AES", PROVIDER)
        val spec = KeyGenParameterSpec.Builder(
            alias,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        generator.init(spec)
        return generator.generateKey()
    }

    /** 明文 → IV(12)||GCM 密文(含 tag)。 */
    @JvmStatic
    fun protect(alias: String, plain: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, secretKey(alias))
        val iv = cipher.iv
        val ct = cipher.doFinal(plain)
        return iv + ct
    }

    /** IV(12)||GCM 密文(含 tag) → 明文；tag 校验失败抛 GeneralSecurityException。 */
    @JvmStatic
    fun unprotect(alias: String, blob: ByteArray): ByteArray {
        require(blob.size > IV_LEN) { "keystore blob too short" }
        val iv = blob.copyOfRange(0, IV_LEN)
        val ct = blob.copyOfRange(IV_LEN, blob.size)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, secretKey(alias), GCMParameterSpec(TAG_BITS, iv))
        return cipher.doFinal(ct)
    }
}
