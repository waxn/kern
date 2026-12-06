package app.kern.notify

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.os.PersistableBundle

/** One-time sign-in codes on the clipboard, for "Copy code" in the app and on new-mail notifications. */
object CodeClip {
    /** ClipDescription.EXTRA_IS_SENSITIVE (Android 13), by value: older systems' keyboards read the same key. */
    private const val IS_SENSITIVE = "android.content.extra.IS_SENSITIVE"

    /**
     * Copies [code], marked sensitive so the system's clipboard preview and keyboards' clipboard
     * suggestions keep it hidden. Returns true when the system shows its own "Copied" note (Android 13
     * and later); before that the caller says so itself.
     */
    fun copy(ctx: Context, code: String): Boolean {
        val clip = ClipData.newPlainText("Sign-in code", code)
        clip.description.extras = PersistableBundle().apply {
            putBoolean(IS_SENSITIVE, true)
        }
        ctx.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(clip)
        return Build.VERSION.SDK_INT >= 33
    }
}
