package app.kern.ui.files

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContract
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.platform.LocalContext
import app.kern.app
import app.kern.data.ApiError
import app.kern.ui.Nav
import app.kern.ui.components.LocalSnack
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.security.MessageDigest

/**
 * Files on the Kern server (uploads under `/media/…`, mail attachments): fetched with the app's
 * session into the cache, then shown in Kern's own PDF viewer, handed to another app, or saved to
 * Downloads. Only server paths are accepted, never full URLs, so a route arriving from outside
 * can't point the session at another site.
 */
object ServerFiles {
    private const val DIR = "files"
    private const val KEEP_MS = 3L * 24 * 60 * 60 * 1000

    fun isPdf(mime: String?, name: String?) =
        mime?.lowercase()?.substringBefore(';')?.trim() == "application/pdf" || name?.lowercase()?.endsWith(".pdf") == true

    fun isServerPath(path: String?) = path != null && path.startsWith("/") && !path.startsWith("//")

    fun safeName(name: String) =
        name.replace(Regex("[\\\\/:*?\"<>|\\p{Cntrl}]"), "_").trim().trimStart('.').ifBlank { "file" }.take(120)

    fun mimeOf(mime: String?, name: String): String =
        mime?.lowercase()?.substringBefore(';')?.trim()?.ifBlank { null }
            ?: android.webkit.MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase())
            ?: "application/octet-stream"

    /** The file at server [path] in the cache, downloading it first unless it's already there. */
    suspend fun fetch(ctx: Context, path: String, name: String): File = withContext(Dispatchers.IO) {
        require(isServerPath(path)) { "Not a file on your Kern server." }
        val api = ctx.app.api
        val root = File(ctx.cacheDir, DIR)
        prune(root)
        val key = MessageDigest.getInstance("SHA-1").digest(path.toByteArray()).joinToString("") { "%02x".format(it) }.take(20)
        val dir = File(root, key).apply { mkdirs() }
        val f = File(dir, safeName(name))
        if (f.exists() && f.length() > 0L) return@withContext f.also { it.setLastModified(System.currentTimeMillis()) }
        val req = okhttp3.Request.Builder().url(api.abs(path)!!).build()
        try {
            api.http.newCall(req).execute().use { r ->
                if (!r.isSuccessful) throw ApiError(r.code, if (r.code == 404) "$name is no longer on the server." else "Couldn't download $name.")
                val tmp = File(dir, "${f.name}.part")
                r.body!!.byteStream().use { input -> tmp.outputStream().use { input.copyTo(it) } }
                if (!tmp.renameTo(f)) throw ApiError(0, "Couldn't save $name.")
            }
        } catch (e: java.io.IOException) {
            throw ApiError(0, "Cannot reach the server.")
        }
        f
    }

    /** Drops cached files nobody has opened for a few days. */
    private fun prune(root: File) {
        File(root.parentFile, "mail").takeIf { it.isDirectory }?.deleteRecursively() // where attachments went before 1.28
        val old = System.currentTimeMillis() - KEEP_MS
        root.listFiles()?.forEach { d -> if ((d.listFiles()?.maxOfOrNull { it.lastModified() } ?: 0L) < old) d.deleteRecursively() }
    }

    fun shareUri(ctx: Context, file: File): Uri = androidx.core.content.FileProvider.getUriForFile(ctx, ctx.packageName + ".files", file)

    /** Hands [file] to whichever app opens [mime]. */
    fun openWith(ctx: Context, file: File, mime: String) {
        val view = Intent(Intent.ACTION_VIEW).setDataAndType(shareUri(ctx, file), mime)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        try {
            ctx.startActivity(view)
        } catch (e: android.content.ActivityNotFoundException) {
            throw ApiError(0, "No app on this phone opens ${file.name}.")
        }
    }

    /** Copies [file] into the phone's Downloads folder (Android 10 and later; no permission needed). */
    suspend fun saveToDownloads(ctx: Context, file: File, name: String, mime: String): Uri = withContext(Dispatchers.IO) {
        check(Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q)
        val resolver = ctx.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, safeName(name))
            put(MediaStore.Downloads.MIME_TYPE, mime)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw ApiError(0, "Couldn't save $name to Downloads.")
        try {
            resolver.openOutputStream(uri)!!.use { out -> file.inputStream().use { it.copyTo(out) } }
            resolver.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw ApiError(0, "Couldn't save $name to Downloads.")
        }
        uri
    }

    suspend fun copyTo(ctx: Context, file: File, target: Uri) = withContext(Dispatchers.IO) {
        ctx.contentResolver.openOutputStream(target)!!.use { out -> file.inputStream().use { it.copyTo(out) } }
    }
}

/** Android's "Save to…" picker for a given name and type (used before Android 10, which has no Downloads API). */
private class SaveAs : ActivityResultContract<Pair<String, String>, Uri?>() {
    override fun createIntent(context: Context, input: Pair<String, String>) =
        Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType(input.second).putExtra(Intent.EXTRA_TITLE, input.first)
    override fun parseResult(resultCode: Int, intent: Intent?): Uri? = intent?.data?.takeIf { resultCode == android.app.Activity.RESULT_OK }
}

/** What a screen can do with a server file: [open] (PDFs in Kern, the rest in another app) and [download]. */
class FileActions internal constructor(
    val open: (path: String, name: String, mime: String?) -> Unit,
    val download: (path: String, name: String, mime: String?) -> Unit,
)

@Composable
fun rememberFileActions(nav: Nav?): FileActions {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val pending = remember { java.util.concurrent.atomic.AtomicReference<File?>() }
    val saveAs = rememberLauncherForActivityResult(SaveAs()) { target ->
        val f = pending.getAndSet(null) ?: return@rememberLauncherForActivityResult
        if (target != null) scope.launch {
            runCatching { ServerFiles.copyTo(ctx, f, target) }.onSuccess { snack.show("Saved ${f.name}") }.onFailure { snack.show("Couldn't save ${f.name}.") }
        }
    }
    return remember(nav) {
        FileActions(
            open = { path, name, mime ->
                if (nav != null && ServerFiles.isPdf(mime, name)) nav.pdf(path, name)
                else scope.launch {
                    snack.show("Opening $name…")
                    try { ServerFiles.openWith(ctx, ServerFiles.fetch(ctx, path, name), ServerFiles.mimeOf(mime, name)) } catch (e: Exception) { snack.error(e) }
                }
            },
            download = { path, name, mime ->
                scope.launch {
                    try {
                        val f = ServerFiles.fetch(ctx, path, name)
                        val type = ServerFiles.mimeOf(mime, name)
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                            ServerFiles.saveToDownloads(ctx, f, name, type)
                            snack.show("Saved $name to Downloads", "Open") { runCatching { ServerFiles.openWith(ctx, f, type) }.onFailure { snack.error(it) } }
                        } else {
                            pending.set(f)
                            saveAs.launch(ServerFiles.safeName(name) to type)
                        }
                    } catch (e: Exception) { snack.error(e) }
                }
            },
        )
    }
}
