package app.kern.ui.files

import android.graphics.Bitmap
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import android.util.LruCache
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.OpenInNew
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.PictureAsPdf
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import app.kern.ui.Nav
import app.kern.ui.components.ErrorState
import app.kern.ui.components.KTopBar
import app.kern.ui.components.LocalSnack
import app.kern.ui.components.Loading
import app.kern.ui.theme.kern
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File

/** An open PDF. Android's renderer handles one page at a time, so every call takes [lock]. */
private class PdfDoc private constructor(val file: File, private val fd: ParcelFileDescriptor, private val renderer: PdfRenderer) {
    private val lock = Mutex()
    private var closed = false
    val count = renderer.pageCount
    /** Width ÷ height of each page, read once so the list can lay out pages before they're drawn. */
    val ratios: FloatArray = FloatArray(count) { i -> renderer.openPage(i).use { it.width.toFloat() / it.height.coerceAtLeast(1) } }

    // Pages drawn so far, keyed by page and width; sized by bytes so a long document can't run the app out of memory.
    private val cache = object : LruCache<String, Bitmap>((Runtime.getRuntime().maxMemory() / 5).coerceAtMost(160L shl 20).toInt()) {
        override fun sizeOf(key: String, value: Bitmap) = value.allocationByteCount
    }

    fun cached(page: Int, width: Int): Bitmap? = cache.get("$page@$width")

    suspend fun render(page: Int, width: Int): Bitmap? = cache.get("$page@$width") ?: lock.withLock {
        withContext(Dispatchers.IO) {
            if (closed) return@withContext null
            renderer.openPage(page).use { p ->
                val height = (width / ratios[page]).toInt().coerceAtLeast(1)
                Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888).apply {
                    eraseColor(android.graphics.Color.WHITE) // PDFs assume paper; transparent pages would show the dark theme through
                    p.render(this, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                }
            }.also { cache.put("$page@$width", it) }
        }
    }

    fun close() {
        CoroutineScope(Dispatchers.IO).launch {
            withContext(NonCancellable) { lock.withLock { closed = true; renderer.close(); fd.close(); cache.evictAll() } }
        }
    }

    companion object {
        suspend fun open(file: File): PdfDoc = withContext(Dispatchers.IO) {
            val fd = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
            try {
                PdfDoc(file, fd, PdfRenderer(fd))
            } catch (e: SecurityException) {
                fd.close(); throw IllegalStateException("This PDF has a password. Open it in another app.")
            } catch (e: Exception) {
                fd.close(); throw IllegalStateException("Kern can't read this PDF. Open it in another app.")
            }
        }
    }
}

private const val MAX_ZOOM = 5f

/**
 * Kern's own PDF viewer for a file on the server: pages in a scrolling list, pinch or double-tap
 * to zoom (pages are redrawn sharp once the fingers lift), Download and Open in another app.
 */
@Composable
fun PdfScreen(nav: Nav, path: String, name: String) {
    val ctx = LocalContext.current
    val k = kern
    val files = rememberFileActions(null)
    val snack = LocalSnack.current
    val scope = rememberCoroutineScope()
    var doc by remember { mutableStateOf<PdfDoc?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var attempt by remember { mutableStateOf(0) }
    val list = rememberLazyListState()
    val title = name.ifBlank { path.substringAfterLast('/') }

    LaunchedEffect(path, attempt) {
        err = null
        try {
            doc = PdfDoc.open(ServerFiles.fetch(ctx, path, title))
        } catch (e: Exception) {
            err = e.message ?: "Couldn't open $title."
        }
    }
    DisposableEffect(doc) { val d = doc; onDispose { d?.close() } }

    val page by remember { derivedStateOf { list.layoutInfo.visibleItemsInfo.maxByOrNull { visibleHeight(it.offset, it.size, list.layoutInfo.viewportEndOffset) }?.index ?: 0 } }
    Column(Modifier.fillMaxSize().background(k.bg).statusBarsPadding()) {
        KTopBar(title, onBack = { nav.back() }, subtitle = doc?.let { "Page ${page + 1} of ${it.count}" }) {
            IconButton(onClick = { files.download(path, title, "application/pdf") }) { Icon(Icons.Outlined.Download, "Download") }
            IconButton(onClick = {
                scope.launch {
                    try { ServerFiles.openWith(ctx, doc?.file ?: ServerFiles.fetch(ctx, path, title), "application/pdf") } catch (e: Exception) { snack.error(e) }
                }
            }) { Icon(Icons.AutoMirrored.Outlined.OpenInNew, "Open in another app") }
        }
        val d = doc
        when {
            err != null -> ErrorState(err!!) { attempt++ }
            d == null -> Loading()
            d.count == 0 -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Icon(Icons.Outlined.PictureAsPdf, null, tint = k.text3)
                    Text("This PDF has no pages.", style = MaterialTheme.typography.bodyMedium, color = k.text3)
                }
            }
            else -> Pages(d, list)
        }
    }
}

private fun visibleHeight(offset: Int, size: Int, end: Int) = minOf(offset + size, end) - maxOf(offset, 0)

@Composable
private fun Pages(doc: PdfDoc, list: androidx.compose.foundation.lazy.LazyListState) {
    val k = kern
    val density = LocalDensity.current
    val scope = rememberCoroutineScope()
    val hs = rememberScrollState()
    var zoom by remember { mutableFloatStateOf(1f) }
    // The zoom pages are drawn at, updated when a gesture ends so pinching doesn't redraw every frame.
    var drawnZoom by remember { mutableFloatStateOf(1f) }
    val moves = remember { Mutex() }

    /** Zooms by [factor] around [focus] (a point in the viewer), keeping that spot under the fingers, and pans by [pan]. */
    fun zoomBy(factor: Float, focus: Offset, pan: Offset = Offset.Zero) {
        val old = zoom
        val new = (old * factor).coerceIn(1f, MAX_ZOOM)
        val f = new / old
        zoom = new
        scope.launch {
            moves.withLock {
                withFrameNanos { } // let the pages take their new size first
                val first = list.firstVisibleItemIndex
                val into = (list.firstVisibleItemScrollOffset + focus.y) * f - focus.y - pan.y
                list.scrollToItem(first, into.toInt().coerceAtLeast(0))
                if (into < 0) list.scrollBy(into)
                withFrameNanos { }
                hs.scrollTo(((hs.value + focus.x) * f - focus.x - pan.x).toInt().coerceIn(0, hs.maxValue))
            }
        }
    }

    BoxWithConstraints(
        Modifier.fillMaxSize().background(k.surface2)
            .pointerInput(Unit) {
                // Two fingers zoom and pan; taken before the lists see them so one-finger scrolling stays theirs.
                awaitEachGesture {
                    awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                    var pinched = false
                    do {
                        val ev = awaitPointerEvent(PointerEventPass.Initial)
                        if (ev.changes.count { it.pressed } >= 2) {
                            pinched = true
                            val z = ev.calculateZoom()
                            val pan = ev.calculatePan()
                            if (z != 1f || pan != Offset.Zero) zoomBy(z, ev.calculateCentroid(useCurrent = true), pan)
                            ev.changes.forEach { if (it.positionChanged()) it.consume() }
                        }
                    } while (ev.changes.any { it.pressed })
                    if (pinched) drawnZoom = zoom
                }
            }
            .pointerInput(Unit) {
                detectTapGestures(onDoubleTap = { at ->
                    zoomBy(if (zoom > 1.05f) 1f / zoom else 2.5f, at)
                    drawnZoom = zoom
                })
            },
    ) {
        val viewport = constraints.maxWidth
        val gap = 8.dp
        val gapPx = with(density) { gap.roundToPx() }
        val pageWidth = ((viewport - 2 * gapPx) * zoom).toInt().coerceAtLeast(1)
        // Sharp at the settled zoom, but never more than about 2,400 pixels wide (a page that size is ~25 MB).
        val drawWidth = ((viewport - 2 * gapPx) * drawnZoom).toInt().coerceIn(1, 2400)
        Box(Modifier.fillMaxSize().horizontalScroll(hs, enabled = zoom > 1f)) {
            LazyColumn(
                state = list,
                modifier = Modifier.width(with(density) { (pageWidth + 2 * gapPx).toDp() }).fillMaxHeight(),
                contentPadding = PaddingValues(gap),
                verticalArrangement = Arrangement.spacedBy(gap),
            ) {
                items(doc.count, key = { it }) { i -> Page(doc, i, drawWidth) }
            }
        }
    }
}

@Composable
private fun Page(doc: PdfDoc, index: Int, width: Int) {
    // Keeps showing the last drawing (at another zoom) until the new one is ready, so zooming never flashes white.
    var bitmap by remember(index) { mutableStateOf(doc.cached(index, width)) }
    LaunchedEffect(index, width) { doc.render(index, width)?.let { bitmap = it } }
    Box(
        Modifier.fillMaxWidth().aspectRatio(doc.ratios[index].coerceIn(0.05f, 20f))
            .clip(RoundedCornerShape(2.dp)).background(Color.White),
    ) {
        bitmap?.let { Image(it.asImageBitmap(), "Page ${index + 1}", contentScale = ContentScale.FillBounds, modifier = Modifier.fillMaxSize()) }
    }
}
