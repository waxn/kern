package app.kern.ui.screens

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.Palette
import androidx.compose.material.icons.outlined.AttachFile
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.material.icons.outlined.DarkMode
import androidx.compose.material.icons.outlined.ExpandLess
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.GppMaybe
import androidx.compose.material.icons.outlined.Image
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material.icons.outlined.LightMode
import androidx.compose.material.icons.outlined.NotificationsOff
import androidx.compose.material.icons.outlined.Report
import androidx.compose.material.icons.outlined.Schedule
import androidx.compose.material3.HorizontalDivider
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.ContactPage
import androidx.compose.material.icons.outlined.Shield
import kotlinx.serialization.decodeFromString
import kotlinx.coroutines.async
import app.kern.ui.components.sparkleIcon
import app.kern.ui.components.tintOr
import androidx.compose.ui.draw.clip
import app.kern.app
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Forward
import androidx.compose.material.icons.automirrored.outlined.Reply
import androidx.compose.material.icons.automirrored.outlined.ReplyAll
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.outlined.Archive
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.Email
import androidx.compose.material.icons.outlined.LocalShipping
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.MarkEmailUnread
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.Snooze
import androidx.compose.material.icons.outlined.Star
import androidx.compose.material.icons.outlined.StarBorder
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material.icons.outlined.WarningAmber
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.ui.focus.FocusDirection
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.viewinterop.AndroidView
import app.kern.data.ApiError
import app.kern.data.MailAddr
import app.kern.data.MailBody
import app.kern.data.MailFolder
import app.kern.data.MailMessage
import app.kern.data.MailStatus
import app.kern.data.MailThread
import app.kern.data.MailThreadDetail
import app.kern.data.PrivateFeedback
import app.kern.data.PrivateSort
import app.kern.data.str
import app.kern.ui.Nav
import app.kern.ui.Workspace
import app.kern.ui.components.EmptyState
import app.kern.ui.components.ErrorState
import app.kern.ui.components.KButton
import app.kern.ui.components.KField
import app.kern.ui.components.Divider
import app.kern.ui.components.KTopBar
import app.kern.ui.components.Loading
import app.kern.ui.components.LocalSnack
import app.kern.ui.components.Pill
import app.kern.ui.components.ago
import app.kern.ui.theme.kern
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZonedDateTime

// Mail in the Android app: the inbox and folders, a conversation, and writing.
// Setting up the account (and two-factor sign-in, which mail needs) happens in
// Kern's web app: Settings → Account and Settings → Mail.

/** Whether [MailGate] shows a notice instead of the mailbox. */
private fun mailGated(status: MailStatus): Boolean {
    val tf = status.twoFactor
    return !tf.enabled || !tf.sessionVerified || (!status.allowed && !status.connected) ||
        (!status.connected && status.account?.str("address").isNullOrBlank())
}

/** Shown instead of mail when something is missing. False when mail can be used. */
@Composable
private fun MailGate(ws: Workspace, status: MailStatus): Boolean {
    val tf = status.twoFactor
    when {
        !tf.enabled -> EmptyState(Icons.Outlined.Lock, "Mail needs two-factor sign-in",
            "Turn it on in Kern's web app (Settings → Account), then sign out here and back in with your code.")
        !tf.sessionVerified -> EmptyState(Icons.Outlined.Lock, "Sign in again with your code",
            "This phone signed in with your password only. Sign out and back in with the code from your authenticator app.",
            action = "Sign out" to { ws.logout(); Unit })
        !status.allowed && !status.connected -> EmptyState(Icons.Outlined.Email, "Mail is turned off", "An administrator has turned mail off on this server.")
        !status.connected && status.account?.str("address").isNullOrBlank() -> EmptyState(Icons.Outlined.Email, "Connect your mailbox",
            "Add your mail account in Kern's web app: Settings → Mail. It shows up here right after.")
        else -> return false
    }
    return true
}

/** Who a conversation is with. The server sends this as `who` (backend/mail/names.py); this is the
 *  same rule for lists cached before it did, so the phone and the web name people alike. */
internal fun who(t: MailThread, me: String): String {
    if (t.who.isNotBlank()) return t.who
    fun first(p: MailAddr) = p.display.split(Regex("[\\s,]+")).firstOrNull().orEmpty().ifBlank { p.display }
    val senders = t.participants.filter { !it.to && !it.addr.equals(me, ignoreCase = true) }
    if (senders.isEmpty()) {
        val to = t.participants.filter { it.to }
        if (to.isNotEmpty()) return "To: " + to.take(3).joinToString(", ") { first(it) } + if (to.size > 3) "…" else ""
    }
    val people = senders.ifEmpty { t.participants.filter { !it.to } }
    if (people.isEmpty()) return "(no sender)"
    if (people.size == 1) return people[0].display
    val a = people.first()
    val b = people.last()
    val short = first(a) != first(b)
    val na = if (short) first(a) else a.display
    val nb = if (short) first(b) else b.display
    return if (people.size == 2) "$na, $nb" else "$na … $nb"
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MailScreen(ws: Workspace, nav: Nav, initialView: String? = null, standalone: Boolean = false) {
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val ctx = LocalContext.current
    // The list outlives the screen: opening a conversation (or writing) and coming back keeps the
    // folder, tab, filter, search and the rows themselves, instead of starting over at the Inbox.
    val m = androidx.lifecycle.viewmodel.compose.viewModel { MailListModel(initialView ?: "inbox", ctx.app.settings.mailTab) }
    var status by m.status
    var folders by m.folders
    var view by m.view
    var query by m.query
    var searching by m.searching
    var unreadOnly by m.unreadOnly
    var tab by m.tab
    var tabs by m.tabs
    val threads = m.threads
    var next by m.next
    var loading by m.loading
    var refreshing by remember { mutableStateOf(false) }
    var error by m.error
    var parcels by m.parcels
    var plainLoaded by m.plainLoaded
    val me = status?.account?.str("address") ?: ""

    /** The Inbox as this phone last saw it. */
    fun cachedInbox(): List<MailThread>? = ctx.app.settings.mailInboxCache?.let { c ->
        runCatching { app.kern.data.KernJson.decodeFromString<List<MailThread>>(c) }.getOrNull()
    }
    // Instant start: the cached Inbox until the server answers.
    LaunchedEffect(Unit) {
        if (standalone) app.kern.notify.Notifications.clearMail(ctx) // you're looking at it now
        if (view == "inbox" && tab == "all" && !unreadOnly && threads.isEmpty()) cachedInbox()?.let { threads.addAll(it); loading = false }
    }
    // The cache follows the list as you change it (archived, read, starred), so the next start doesn't
    // bring back what you already dealt with; only the plain Inbox (All, no filter, no search) is kept.
    LaunchedEffect(Unit) {
        androidx.compose.runtime.snapshotFlow {
            if (plainLoaded && view == "inbox" && tab == "all" && !searching && !unreadOnly && !loading && error == null) threads.take(60) else null
        }.collect { rows ->
            if (rows != null) runCatching {
                ctx.app.settings.mailInboxCache = app.kern.data.KernJson.encodeToString(kotlinx.serialization.builtins.ListSerializer(MailThread.serializer()), rows)
            }
        }
    }

    /** Refreshes only the folders and their unread numbers (after reading, archiving, …). */
    suspend fun recount() {
        runCatching { ws.kern.mailFolders() }.getOrNull()?.let { folders = it.folders; tabs = it.tabs }
    }

    /** Loads the list (or its next page); [counts] also refreshes the folders and their unread numbers. */
    suspend fun load(more: Boolean = false, counts: Boolean = false) {
        val asked = Triple(view, unreadOnly, query.takeIf { searching && it.isNotBlank() })
        val askedTab = if (view == "inbox" && !searching && tab != "all") tab else null
        // False once another folder, tab, filter or search was picked while this was on its way.
        fun current() = asked == Triple(view, unreadOnly, query.takeIf { searching && it.isNotBlank() }) &&
            askedTab == (if (view == "inbox" && !searching && tab != "all") tab else null)
        try {
            val r = kotlinx.coroutines.coroutineScope {
                val f = if (folders.isEmpty() || counts) async { runCatching { ws.kern.mailFolders() }.getOrNull() } else null
                val t = async {
                    ws.kern.mailThreads(apiView(view), q = asked.third, cursor = if (more) next else null,
                        unread = unreadOnly && !searching && view !in setOf("snoozed", "sent", "drafts"), category = askedTab)
                }
                f?.await()?.let { folders = it.folders; tabs = it.tabs }
                t.await()
            }
            if (!current()) return
            if (!more) threads.clear()
            // A page asked for before new mail arrived can repeat rows that are already shown.
            val shown = threads.mapTo(HashSet()) { it.id }
            threads.addAll(r.threads.filter { shown.add(it.id) })
            next = r.next
            error = null
            // Only rows from the plain Inbox (no tab, filter or search) may become the cached Inbox.
            plainLoaded = askedTab == null && asked == Triple("inbox", false, null)
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e // a newer load took over
        } catch (e: ApiError) {
            if (e.status == 403) status = runCatching { ws.kern.mailStatus() }.getOrNull() ?: status
            else if (current()) error = e.message
        } catch (e: Exception) {
            if (current()) error = e.message
        } finally {
            if (current()) loading = false
        }
    }
    LaunchedEffect(Unit) {
        // Back from a conversation the list already knows the account; the load below refreshes it quietly.
        if (status == null) status = runCatching { ws.kern.mailStatus() }.getOrElse { error = it.message; null }
    }
    LaunchedEffect(status, view, unreadOnly, tab) {
        val s = status ?: return@LaunchedEffect
        if (s.twoFactor.enabled && s.twoFactor.sessionVerified && (s.connected || !s.account?.str("address").isNullOrBlank())) {
            loading = true
            load(counts = true) // back from a conversation that was just read, the unread numbers changed too
        }
    }

    suspend fun loadParcels() {
        runCatching { ws.kern.mailPackages() }.getOrNull()?.let { parcels = it.active }
    }
    // Live: mail read, archived or arriving anywhere else shows here within a second or two,
    // the same feed the web app and the notifications use.
    LaunchedEffect(status) {
        val s = status ?: return@LaunchedEffect
        if (!s.twoFactor.sessionVerified || !s.connected) return@LaunchedEffect
        loadParcels()
        var since: Long? = runCatching { ws.kern.mailChanges(null).last }.getOrNull()
        while (true) {
            try {
                val r = ws.kern.mailChanges(since, 25)
                val changed = r.reset || r.events.isNotEmpty()
                since = r.last
                if (changed && !searching) load(counts = true)
                if (r.events.any { it.kind == "package" }) loadParcels()
                if (changed && view == "inbox") app.kern.notify.Notifications.clearMail(ctx)
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (_: Exception) {
                kotlinx.coroutines.delay(5_000)
            }
        }
    }

    val h24 = android.text.format.DateFormat.is24HourFormat(ctx)
    // A list read from the top stays at the top when new mail or the package strip arrives above
    // (a keyed list otherwise keeps the old first row in place and hides what's new above it).
    val listState = androidx.compose.foundation.lazy.rememberLazyListState()
    var pinned by m.pinned
    // The search field, folder line and tabs scroll away with the list, finger for finger, and come back
    // as soon as you scroll up (ui/components/CollapsingHeader.kt). A list moved to its top by the app
    // (new mail while pinned there) shows them too.
    val header = m.header
    LaunchedEffect(listState) {
        androidx.compose.runtime.snapshotFlow {
            !listState.isScrollInProgress && listState.firstVisibleItemIndex == 0 && listState.firstVisibleItemScrollOffset == 0
        }.collect { top -> if (top) header.show() }
    }
    LaunchedEffect(listState) {
        androidx.compose.runtime.snapshotFlow { listState.isScrollInProgress }.collect { moving ->
            if (!moving) pinned = listState.firstVisibleItemIndex == 0 && listState.firstVisibleItemScrollOffset == 0
        }
    }
    LaunchedEffect(threads.firstOrNull()?.id, parcels.isNotEmpty(), view) {
        if (pinned && (listState.firstVisibleItemIndex != 0 || listState.firstVisibleItemScrollOffset != 0)) listState.scrollToItem(0)
    }
    var snoozing by remember { mutableStateOf<MailThread?>(null) }
    var menuFor by remember { mutableStateOf<Long?>(null) }

    fun replace(t: MailThread, with: MailThread) {
        val i = threads.indexOfFirst { it.id == t.id }
        if (i >= 0) threads[i] = with
    }

    val roles = rolesOf(folders)
    /** The folder being looked at; null for Starred, All mail and search. */
    val here = folders.firstOrNull { (it.role.isNotBlank() && it.role == view) || "f${it.id}" == view }?.id

    /** Takes [t] out of the list, does [act] and offers Undo, which puts it back where it was. */
    fun leave(t: MailThread, act: MailAct, done: String, vararg extra: Pair<String, Any?>) {
        threads.removeAll { it.id == t.id }
        val undo = inverseOf(act, roles)
        scope.launch {
            try {
                ws.kern.mailAction(listOf(t.id), act.action, *act.extras, *extra)
                if (t.unread > 0) launch { recount() }
                if (undo == null) { snack.show(done); return@launch }
                val r = snack.host.showSnackbar(done, actionLabel = "Undo", duration = androidx.compose.material3.SnackbarDuration.Short)
                if (r == androidx.compose.material3.SnackbarResult.ActionPerformed) {
                    ws.kern.mailAction(listOf(t.id), undo.action, *undo.extras)
                    load(counts = true)
                }
            } catch (e: Exception) { snack.error(e); load() }
        }
    }

    /** Swipe right: Archive, or back to the Inbox from Archive and Trash (the web's rule). */
    fun moveOut(t: MailThread) {
        if (view == "archive" || view == "trash") leave(t, MailAct("inbox", here), "Moved to Inbox")
        else leave(t, MailAct("archive", here), "Archived")
    }

    fun snooze(t: MailThread, at: java.time.LocalDateTime) {
        snoozing = null
        if (view != "snoozed") threads.removeAll { it.id == t.id }
        scope.launch {
            try {
                ws.kern.mailAction(listOf(t.id), "snooze", "until" to at.isoOffset(), *MailAct("snooze", here).extras)
                val r = snack.host.showSnackbar("Snoozed until " + inSentence(snoozeLabel(at, h24)), actionLabel = "Undo", duration = androidx.compose.material3.SnackbarDuration.Short)
                if (r == androidx.compose.material3.SnackbarResult.ActionPerformed) { ws.kern.mailAction(listOf(t.id), "unsnooze"); load() }
                else if (view == "snoozed") load()
            } catch (e: Exception) { snack.error(e); load() }
        }
    }

    fun star(t: MailThread) {
        replace(t, t.copy(starred = !t.starred))
        scope.launch {
            runCatching { ws.kern.mailAction(listOf(t.id), if (t.starred) "unstar" else "star") }
                .onSuccess { if (view == "starred" && t.starred) threads.removeAll { it.id == t.id } }
                .onFailure { replace(t, t); snack.error(it) }
        }
    }

    /** The long-press menu on a row. */
    val swipeRightChoice by ctx.app.settings.swipeRight.collectAsState()
    val swipeLeftChoice by ctx.app.settings.swipeLeft.collectAsState()
    fun rowAction(t: MailThread, action: String) {
        when (action) {
            "read", "unread" -> {
                replace(t, t.copy(unread = if (action == "read") 0 else maxOf(1, t.count)))
                scope.launch {
                    runCatching { ws.kern.mailAction(listOf(t.id), action) }.onSuccess { recount() }.onFailure { replace(t, t); snack.error(it) }
                }
            }
            "archive", "inbox" -> moveOut(t)
            "snooze" -> snoozing = t
            "star" -> star(t)
            "trash" -> leave(t, MailAct("trash", here), "Moved to Trash")
        }
    }

    val title = when (view) {
        "starred" -> "Starred"
        "all" -> "All mail"
        else -> folders.firstOrNull { it.role == view || "f${it.id}" == view }?.displayName ?: "Inbox"
    }
    // The number beside the folder's name: unread mail there (the Inbox's, a folder of your own's, Junk's).
    val titleCount = if (view == "starred" || view == "all") 0 else folders.firstOrNull { it.role == view || "f${it.id}" == view }
        ?.takeIf { view == "inbox" || view == "junk" || view.startsWith("f") }?.unread ?: 0
    val user by ws.session.collectAsState()
    val face = MailAddr(name = (user as? app.kern.ui.Session.SignedIn)?.user?.username.orEmpty(), addr = me)
    val drawer = androidx.compose.material3.rememberDrawerState(androidx.compose.material3.DrawerValue.Closed)
    fun openDrawer() { scope.launch { drawer.open() } }
    fun closeDrawer() { scope.launch { drawer.close() } }
    androidx.activity.compose.BackHandler(enabled = drawer.isOpen) { closeDrawer() }
    fun closeSearch() { searching = false; query = ""; plainLoaded = false; scope.launch { load() } }
    androidx.activity.compose.BackHandler(enabled = searching && !drawer.isOpen) { closeSearch() }

    /** Shows another folder (or Starred, All mail). */
    fun pick(v: String) {
        closeDrawer()
        pinned = true
        if (searching) {
            searching = false; query = ""; plainLoaded = false
            // Same folder as before the search: nothing else reloads it, so this does.
            if (v == view) { loading = true; scope.launch { load() } }
        }
        if (v != view) {
            // Not the last folder's mail under this one's name while it loads.
            threads.clear(); next = null; error = null; loading = true
            if (v == "inbox" && tab == "all" && !unreadOnly) cachedInbox()?.let { threads.addAll(it) }
            view = v
        }
    }
    val ready = status?.let { it.twoFactor.sessionVerified && it.connected } == true
    val card = cardColor(kern)

    // Folders live in a side drawer that slides in from the menu button (or the folder's name); it
    // only follows the finger once open, so a right swipe on a conversation still archives it.
    androidx.compose.material3.ModalNavigationDrawer(
        drawerState = drawer,
        gesturesEnabled = drawer.isOpen,
        scrimColor = androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.45f),
        drawerContent = {
            MailDrawer(
                me = face, folders = folders, view = view, parcels = parcels.size,
                onPick = ::pick,
                onPackages = { closeDrawer(); nav.go("mail/packages") },
                onContacts = { closeDrawer(); nav.go("mail/contacts") },
                onAsk = { closeDrawer(); nav.go("mail/ai") },
                onSettings = if (standalone) ({ closeDrawer(); nav.go("mail-settings") }) else null,
                onOpenKern = if (standalone && app.kern.BuildConfig.MAIL_APP) ({ closeDrawer(); app.kern.ui.openInKern(ctx, "home") }) else null,
                open = drawer.targetValue == androidx.compose.material3.DrawerValue.Open,
            )
        },
    ) {
    Box(Modifier.fillMaxSize().background(kern.bg)) {
        header.locked = { searching }
        header.scrolled = { if (listState.firstVisibleItemIndex == 0) listState.firstVisibleItemScrollOffset else Int.MAX_VALUE }
        val s = status
        val gated = s != null && mailGated(s)
        val top = with(LocalDensity.current) { header.height.toDp() }
        val pull = androidx.compose.material3.pulltorefresh.rememberPullToRefreshState()
        // The search field, folder line and tabs float over the list and slide with it, finger for finger
        // (ui/components/CollapsingHeader.kt); the list starts under them and scrolls beneath them.
        Box(Modifier.fillMaxSize().statusBarsPadding().clipToBounds().nestedScroll(header)) {
            when {
                s == null && error == null -> Loading(Modifier.padding(top = top))
                s == null -> Box(Modifier.padding(top = top)) { ErrorState(error ?: "") { scope.launch { status = runCatching { ws.kern.mailStatus() }.getOrNull() } } }
                gated -> Box(Modifier.padding(top = top)) { MailGate(ws, s!!) }
                else -> PullToRefreshBox(
                    isRefreshing = refreshing,
                    onRefresh = {
                            scope.launch {
                                refreshing = true
                                runCatching { ws.kern.mailCheckNow() } // ask the server to look for new mail now
                                load(counts = true)
                                kotlinx.coroutines.delay(900); load(counts = true) // the check usually lands within a second
                                refreshing = false
                            }
                        },
                    modifier = Modifier.fillMaxSize(),
                    state = pull,
                    indicator = {
                        androidx.compose.material3.pulltorefresh.PullToRefreshDefaults.Indicator(
                            state = pull, isRefreshing = refreshing,
                            modifier = Modifier.align(Alignment.TopCenter).padding(top = top),
                            containerColor = kern.surface, color = kern.accent,
                        )
                    },
                ) {
                    when {
                        loading && threads.isEmpty() -> Loading(Modifier.padding(top = top))
                        error != null && threads.isEmpty() -> Box(Modifier.padding(top = top)) { ErrorState(error!!) { scope.launch { loading = true; load() } } }
                        threads.isEmpty() -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(top = top)) { // still pulls to refresh
                            val (head, line) = emptyText(view, searching, unreadOnly)
                            EmptyState(if (view == "inbox" && !searching) Icons.Outlined.Inbox else Icons.Outlined.Email, head, line)
                        }
                        else -> LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = PaddingValues(top = top)) {
                                if (view == "inbox" && !searching && parcels.isNotEmpty()) item(key = "parcels") {
                                    ParcelStrip(parcels) { p -> nav.go(p.threadId?.let { "mail/thread/$it" } ?: "mail/packages") }
                                }
                                // Like the web: headings by day, except for Snoozed (sorted by wake-up time).
                                // Each day's conversations are one stack of cards, round at its top and bottom.
                                val grouped = view != "snoozed"
                                val today = LocalDate.now()
                                val rows = threads.toList()
                                val groups = rows.map { if (grouped) timeGroup(it.lastDate, today) else "" }
                                val seenGroups = HashSet<String>()
                                rows.forEachIndexed { i, t ->
                                    val g = groups[i]
                                    val first = i == 0 || groups[i - 1] != g
                                    val last = i == rows.lastIndex || groups[i + 1] != g
                                    if (grouped && first) {
                                        val k = if (seenGroups.add(g)) "g:$g" else "g:$g:${t.id}"
                                        stickyHeader(key = k, contentType = "group") {
                                            Box(Modifier.fillMaxWidth().background(kern.bg)) {
                                                Ledger(g, Modifier.padding(start = 28.dp, end = 16.dp, top = 14.dp, bottom = 8.dp))
                                            }
                                        }
                                    }
                                    item(key = t.id, contentType = "thread") {
                                        SwipeRow(
                                            right = swipeAction(swipeRightChoice, t, view, ::rowAction),
                                            left = swipeAction(swipeLeftChoice, t, view, ::rowAction),
                                            modifier = Modifier.animateItem(fadeInSpec = null, placementSpec = null, fadeOutSpec = null) // the row folds itself away
                                                .padding(start = 12.dp, end = 12.dp, top = if (first) 0.dp else 3.dp)
                                                .clip(cardShape(first, last)),
                                            scrolling = { listState.isScrollInProgress },
                                            background = card,
                                        ) {
                                            ThreadRow(t, me, h24, view,
                                                onStar = { star(t) },
                                                onLongClick = { menuFor = t.id },
                                                menu = menuFor == t.id,
                                                onMenuClose = { menuFor = null },
                                                onMenu = { action -> menuFor = null; rowAction(t, action) },
                                            ) { nav.go("mail/thread/${t.id}") }
                                        }
                                    }
                                }
                                if (next != null) item {
                                    LaunchedEffect(next) { load(more = true) }
                                    Loading(Modifier.height(64.dp))
                                } else if (threads.size >= 20) item(key = "end") { // not under a list that fits on the screen anyway
                                    Text("No more messages", style = MaterialTheme.typography.bodySmall, color = kern.text3,
                                        textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                                        modifier = Modifier.fillMaxWidth().padding(top = 18.dp, bottom = 4.dp))
                                }
                            item { Spacer(Modifier.height(104.dp).navigationBarsPadding()) } // the last row clears the write button
                        }
                    }
                }
            }
            // The header itself: drawn over the list, moved without being measured again.
            val lifted by remember {
                androidx.compose.runtime.derivedStateOf {
                    header.offset < 0f || listState.firstVisibleItemIndex > 0 || listState.firstVisibleItemScrollOffset > 0
                }
            }
            Column(
                Modifier.fillMaxWidth().onSizeChanged { header.height = it.height }
                    .graphicsLayer { translationY = header.offset }.background(kern.bg),
            ) {
                MailSearchBar(
                    searching = searching, query = query, onQuery = { query = it },
                    onOpenSearch = { searching = true },
                    onSearch = { scope.launch { loading = true; load() } },
                    onCloseSearch = ::closeSearch,
                    onMenu = if (standalone) ({ openDrawer() }) else null,
                    onBack = if (standalone) null else ({ nav.back() }),
                    me = face,
                    onAvatar = { if (standalone) nav.go("mail-settings") else openDrawer() },
                )
                if (s != null && !gated && !searching) {
                    var more by remember { mutableStateOf(false) }
                        MailFolderBar(
                            title = title, count = titleCount, onFolders = ::openDrawer,
                            filterable = view !in setOf("snoozed", "sent", "drafts"),
                            unreadOnly = unreadOnly, onUnreadOnly = { unreadOnly = it; plainLoaded = false },
                            onAsk = { nav.go("mail/ai") },
                        ) {
                            Box {
                                IconButton(onClick = { more = true }) { Icon(Icons.Outlined.MoreVert, "More", tint = kern.text2) }
                                DropdownMenu(expanded = more, onDismissRequest = { more = false }) {
                                    DropdownMenuItem(text = { Text("Packages" + if (parcels.isNotEmpty()) " (${parcels.size})" else "") },
                                        leadingIcon = { Icon(Icons.Outlined.LocalShipping, null) }, onClick = { more = false; nav.go("mail/packages") })
                                    DropdownMenuItem(text = { Text("Contacts") }, leadingIcon = { Icon(Icons.Outlined.ContactPage, null) },
                                        onClick = { more = false; nav.go("mail/contacts") })
                                    if (standalone) DropdownMenuItem(text = { Text("Settings") }, leadingIcon = { Icon(Icons.Outlined.Settings, null) },
                                        onClick = { more = false; nav.go("mail-settings") })
                                }
                            }
                        }
                        if (view == "inbox") InboxCategoryChips(tab, tabs) { t ->
                            if (t != tab) {
                                threads.clear(); next = null; error = null; loading = true
                                if (t == "all" && !unreadOnly) cachedInbox()?.let { threads.addAll(it) }
                                tab = t
                                ctx.app.settings.mailTab = t
                            }
                        }
                }
                // A hairline under it once mail is scrolled beneath it.
                Box(Modifier.fillMaxWidth().height(1.dp).background(if (lifted) kern.border else Color.Transparent))
            }
        }
        if (ready) {
            // Rises over a snackbar ("Archived · Undo") instead of sitting on top of it.
            val lift by androidx.compose.animation.core.animateDpAsState(if (snack.host.currentSnackbarData != null) 64.dp else 0.dp, label = "fab")
            FloatingActionButton(
                onClick = { nav.go("mail/compose") },
                shape = CircleShape,
                containerColor = kern.accent, contentColor = kern.onAccent,
                modifier = Modifier.align(Alignment.BottomEnd).navigationBarsPadding().padding(end = 18.dp, bottom = 22.dp + lift).size(64.dp),
            ) { Icon(Icons.Outlined.Edit, "Write", Modifier.size(26.dp)) }
        }
        snoozing?.let { t -> SnoozeSheet(h24, onDismiss = { snoozing = null }) { at -> snooze(t, at) } }
    }
    }
}

/** Reply all only when it would reach more than one person besides you (else it's just Reply). */
internal fun replyAllHelps(m: MailMessage, mine: Set<String>): Boolean =
    ((if (m.fromMe) emptyList() else listOf(m.from)) + m.to + m.cc).map { it.addr.trim().lowercase() }
        .filter { it.isNotEmpty() && it !in mine }.distinct().size > 1

/** What [MailScreen] keeps while a conversation, a reply or Settings sits on top of it. */
class MailListModel(initialView: String, initialTab: String) : androidx.lifecycle.ViewModel() {
    val status = mutableStateOf<MailStatus?>(null)
    val folders = mutableStateOf<List<MailFolder>>(emptyList())
    val view = mutableStateOf(initialView)
    val query = mutableStateOf("")
    val searching = mutableStateOf(false)
    val unreadOnly = mutableStateOf(false)
    val tab = mutableStateOf(initialTab)
    val tabs = mutableStateOf<Map<String, app.kern.data.MailTab>>(emptyMap())
    val threads = androidx.compose.runtime.mutableStateListOf<MailThread>()
    val next = mutableStateOf<String?>(null)
    val loading = mutableStateOf(true)
    val error = mutableStateOf<String?>(null)
    val parcels = mutableStateOf<List<app.kern.data.MailPackage>>(emptyList())
    val pinned = mutableStateOf(true)
    val header = app.kern.ui.components.CollapsingHeader()
    /** The rows shown came from the plain Inbox, so they may be cached as it. */
    val plainLoaded = mutableStateOf(false)
}

private val ROLE_VIEWS = setOf("inbox", "snoozed", "drafts", "sent", "archive", "junk", "trash")

internal fun rolesOf(folders: List<MailFolder>) = MailRoles(
    inbox = folders.firstOrNull { it.role == "inbox" }?.id,
    archive = folders.firstOrNull { it.role == "archive" }?.id,
    trash = folders.firstOrNull { it.role == "trash" }?.id,
    junk = folders.firstOrNull { it.role == "junk" }?.id,
)

/** The list's view as the server takes it: folders by role, "f12" (a folder of your own) as folder:12. */
internal fun apiView(v: String): String = when {
    v == "starred" || v == "all" || v in ROLE_VIEWS -> v
    v.startsWith("f") && v.drop(1).toLongOrNull() != null -> "folder:" + v.drop(1)
    else -> "all"
}

/** What an empty list says. */
internal fun emptyText(view: String, searching: Boolean, unreadOnly: Boolean): Pair<String, String?> = when {
    searching -> "No matches" to "Try other words, or fewer of them."
    unreadOnly -> "No unread mail" to null
    view == "inbox" -> "All caught up" to "New mail shows up here."
    view == "starred" -> "Nothing starred" to "Star a conversation to keep it here."
    view == "snoozed" -> "Nothing snoozed" to "Swipe a conversation left to have it come back later."
    view == "drafts" -> "No drafts" to null
    view == "sent" -> "Nothing sent yet" to null
    view == "junk" -> "No junk" to null
    view == "trash" -> "Trash is empty" to null
    else -> "Nothing here" to null
}

/** A search match from the server: the matched words sit between \u0002 and \u0003. */
private fun hitText(hit: String, strong: androidx.compose.ui.graphics.Color) = androidx.compose.ui.text.buildAnnotatedString {
    hit.split('\u0002').forEachIndexed { i, piece ->
        val parts = piece.split('\u0003', limit = 2)
        if (i > 0 && parts.size == 2) {
            pushStyle(androidx.compose.ui.text.SpanStyle(color = strong, fontWeight = FontWeight.SemiBold))
            append(parts[0]); pop(); append(parts[1])
        } else append(piece.replace("\u0003", ""))
    }
}

/** Packages on the way, small, at the top of the Inbox (the same strip as the web app). */
@Composable
private fun ParcelStrip(parcels: List<app.kern.data.MailPackage>, onOpen: (app.kern.data.MailPackage) -> Unit) {
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        parcels.take(6).forEach { p ->
            val hot = p.status == "out_for_delivery" || p.status == "ready_for_pickup"
            Row(Modifier.clip(androidx.compose.foundation.shape.RoundedCornerShape(14.dp)).background(kern.surface2)
                .clickable { onOpen(p) }.padding(horizontal = 10.dp, vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Outlined.LocalShipping, null, tint = if (p.status == "exception") kern.danger else kern.text3, modifier = Modifier.size(14.dp))
                Spacer(Modifier.width(6.dp))
                Text(p.merchant.ifBlank { p.carrierName }, style = MaterialTheme.typography.labelMedium, color = kern.text, maxLines = 1)
                Spacer(Modifier.width(6.dp))
                Text(arrival(p), style = MaterialTheme.typography.labelMedium, color = if (hot) kern.accent else kern.text2, maxLines = 1)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MailPackagesScreen(ws: Workspace, nav: Nav) {
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val ctx = LocalContext.current
    var data by remember { mutableStateOf<app.kern.data.MailPackages?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var refreshing by remember { mutableStateOf(false) }
    val listState = androidx.compose.foundation.lazy.rememberLazyListState()
    suspend fun load() {
        try { data = ws.kern.mailPackages(); error = null } catch (e: Exception) { error = e.message }
    }
    LaunchedEffect(Unit) { load() }
    Column(Modifier.fillMaxSize().background(kern.bg).statusBarsPadding()) {
        KTopBar("Packages", onBack = { nav.back() })
        val d = data
        when {
            d == null && error == null -> Loading()
            d == null -> ErrorState(error!!) { scope.launch { load() } }
            else -> PullToRefreshBox(isRefreshing = refreshing, onRefresh = { scope.launch { refreshing = true; load(); refreshing = false } }) {
                LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 32.dp)) {
                    if (d.active.isEmpty() && d.delivered.isEmpty()) item { EmptyState(Icons.Outlined.LocalShipping, "No packages", "Shipping emails with a tracking number show up here.") }
                    if (d.active.isNotEmpty()) item { SectionLabel("On the way") }
                    items(d.active, key = { "a" + it.id }) { p -> PackageItem(p, nav, ctx) { action ->
                        scope.launch { runCatching { ws.kern.mailPackageAction(p.id, action) }.onFailure { snack.error(it) }; load() } } }
                    if (d.delivered.isNotEmpty()) item { SectionLabel("Delivered") }
                    items(d.delivered, key = { "d" + it.id }) { p -> PackageItem(p, nav, ctx) { action ->
                        scope.launch { runCatching { ws.kern.mailPackageAction(p.id, action) }.onFailure { snack.error(it) }; load() } } }
                }
            }
        }
    }
}

@Composable
private fun SectionLabel(text: String) {
    Text(text.uppercase(), style = MaterialTheme.typography.labelSmall, color = kern.text3, modifier = Modifier.padding(top = 14.dp, bottom = 6.dp))
}

@Composable
private fun PackageItem(p: app.kern.data.MailPackage, nav: Nav, ctx: android.content.Context, act: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val tone = when (p.status) { "delivered" -> kern.green; "exception" -> kern.danger; "out_for_delivery", "ready_for_pickup" -> kern.accent; else -> kern.text2 }
    Column(Modifier.padding(vertical = 4.dp).fillMaxWidth().clip(androidx.compose.foundation.shape.RoundedCornerShape(12.dp))
        .background(kern.surface).clickable { open = !open }.padding(14.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(listOf(p.carrierName, p.merchant).filter { it.isNotBlank() }.joinToString(" · "), style = MaterialTheme.typography.labelMedium, color = kern.text3, maxLines = 1)
                Text(arrival(p), style = MaterialTheme.typography.titleMedium, color = kern.text)
            }
            Text(p.statusLabel, style = MaterialTheme.typography.labelMedium, color = tone)
        }
        Row(Modifier.padding(top = 10.dp).fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            repeat(4) { i -> Box(Modifier.weight(1f).height(4.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(2.dp)).background(if (i <= p.step) tone else kern.border)) }
        }
        if (open) {
            Text(p.number, style = MaterialTheme.typography.bodySmall, color = kern.text3, modifier = Modifier.padding(top = 8.dp))
            Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (p.threadId != null) KButton("Email") { nav.go("mail/thread/${p.threadId}") }
                if (p.trackUrl.isNotBlank()) KButton("Track") {
                    runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(p.trackUrl)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                }
                if (p.status != "delivered") KButton("Got it") { act("delivered") }
            }
        }
    }
}

/** One conversation in the list, laid out like the web's ThreadList row. */
/** "Copy code" on a conversation that just brought a sign-in code, like Gmail's list. */
@Composable
private fun CodeChip(code: String) {
    val k = kern
    val ctx = LocalContext.current
    val snack = LocalSnack.current
    Spacer(Modifier.width(6.dp))
    Row(
        Modifier.clip(CircleShape).border(1.dp, k.border, CircleShape)
            .clickable(onClickLabel = "Copy code $code") { if (!app.kern.notify.CodeClip.copy(ctx, code)) snack.show("Code copied") }
            .padding(horizontal = 8.dp, vertical = 1.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Outlined.ContentCopy, null, tint = k.text2, modifier = Modifier.size(12.dp))
        Spacer(Modifier.width(4.dp))
        Text(code, fontSize = 12.5.sp, lineHeight = 17.sp, fontWeight = FontWeight.SemiBold, color = k.text,
            fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace, maxLines = 1)
    }
}

@Composable
private fun ThreadRow(
    t: MailThread, me: String, h24: Boolean, view: String,
    onStar: () -> Unit, onLongClick: () -> Unit, menu: Boolean, onMenuClose: () -> Unit, onMenu: (String) -> Unit,
    onClick: () -> Unit,
) {
    val k = kern
    val unread = t.unread > 0
    // A card: their picture, then who, when (and a dot while unread); the subject; the preview with a star at its end.
    Box {
        Row(
            Modifier.fillMaxWidth()
                .combinedClickable(onClick = onClick, onLongClick = onLongClick)
                .padding(start = 14.dp, end = 6.dp, top = 12.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            MailAvatar(threadFace(t, me), size = 42.dp, modifier = Modifier.padding(bottom = 6.dp))
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Row(Modifier.padding(end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        androidx.compose.ui.text.buildAnnotatedString {
                            append(who(t, me))
                            if (t.count > 1) {
                                pushStyle(androidx.compose.ui.text.SpanStyle(color = k.text3, fontWeight = FontWeight.Normal, fontSize = 12.sp))
                                append("  ${t.count}")
                                pop()
                            }
                        },
                        maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 15.sp, lineHeight = 20.sp,
                        color = if (unread) k.text else k.text2,
                        fontWeight = if (unread) FontWeight.SemiBold else FontWeight.Medium,
                        modifier = Modifier.weight(1f),
                    )
                    if (t.risk == "high" || t.risk == "medium") {
                        Spacer(Modifier.width(6.dp))
                        Icon(Icons.Outlined.GppMaybe, if (t.risk == "high") "High phishing risk" else "Medium phishing risk",
                            tint = if (t.risk == "high") k.danger else k.orange, modifier = Modifier.size(15.dp))
                    }
                    if (t.hasAttachments) {
                        Spacer(Modifier.width(6.dp))
                        Icon(Icons.Outlined.AttachFile, "Has attachments", tint = k.text3, modifier = Modifier.size(14.dp))
                    }
                    if (t.muted) {
                        Spacer(Modifier.width(6.dp))
                        Icon(Icons.Outlined.NotificationsOff, "Muted", tint = k.text3, modifier = Modifier.size(14.dp))
                    }
                    Spacer(Modifier.width(8.dp))
                    if (t.snoozeUntil != null) {
                        Icon(Icons.Outlined.Schedule, "Snoozed", tint = k.accent, modifier = Modifier.size(12.dp))
                        Spacer(Modifier.width(3.dp))
                        Text(snoozeLabel(t.snoozeUntil, h24), fontSize = 12.sp, lineHeight = 15.sp, color = k.accent, maxLines = 1)
                    } else {
                        Text(mailDate(t.lastDate, h24), fontSize = 12.5.sp, lineHeight = 15.sp, maxLines = 1,
                            color = if (unread) k.accent else k.text3, fontWeight = if (unread) FontWeight.SemiBold else FontWeight.Normal)
                    }
                    if (unread) Box(Modifier.padding(start = 6.dp).size(7.dp).clip(CircleShape).background(k.accent).semantics { contentDescription = "Unread" })
                }
                Text(t.subject.ifBlank { "(no subject)" }, maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 14.5.sp, lineHeight = 19.sp,
                    color = if (unread) k.text else k.text2, fontWeight = if (unread) FontWeight.SemiBold else FontWeight.Normal,
                    modifier = Modifier.padding(top = 1.dp, end = 8.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    val preview = if (t.hit.isNotBlank()) hitText(t.hit, k.text) else androidx.compose.ui.text.AnnotatedString(t.snippet)
                    Text(preview, maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 13.5.sp, lineHeight = 18.sp, color = k.text3,
                        modifier = Modifier.weight(1f))
                    t.code?.let { code -> CodeChip(code) }
                    Box(Modifier.padding(start = 4.dp).size(34.dp).clip(CircleShape).clickable(onClick = onStar), contentAlignment = Alignment.Center) {
                        Icon(if (t.starred) Icons.Filled.Star else Icons.Outlined.StarBorder, if (t.starred) "Unstar" else "Star",
                            tint = if (t.starred) k.yellow else k.text3, modifier = Modifier.size(20.dp))
                    }
                }
            }
        }
        DropdownMenu(expanded = menu, onDismissRequest = onMenuClose, offset = androidx.compose.ui.unit.DpOffset(24.dp, 0.dp)) {
            DropdownMenuItem(text = { Text(if (unread) "Mark read" else "Mark unread") }, leadingIcon = { Icon(Icons.Outlined.MarkEmailUnread, null) },
                onClick = { onMenu(if (unread) "read" else "unread") })
            DropdownMenuItem(text = { Text(if (t.starred) "Unstar" else "Star") }, leadingIcon = { Icon(Icons.Outlined.StarBorder, null) }, onClick = { onMenu("star") })
            if (view != "drafts" && view != "sent") {
                DropdownMenuItem(text = { Text("Snooze…") }, leadingIcon = { Icon(Icons.Outlined.Schedule, null) }, onClick = { onMenu("snooze") })
            }
            if (view == "archive" || view == "trash") {
                DropdownMenuItem(text = { Text("Move to Inbox") }, leadingIcon = { Icon(Icons.Outlined.Inbox, null) }, onClick = { onMenu("inbox") })
            } else {
                DropdownMenuItem(text = { Text("Archive") }, leadingIcon = { Icon(Icons.Outlined.Archive, null) }, onClick = { onMenu("archive") })
            }
            if (view != "trash") {
                DropdownMenuItem(text = { Text("Move to Trash") }, leadingIcon = { Icon(Icons.Outlined.Delete, null) }, onClick = { onMenu("trash") })
            }
        }
    }
}

@Composable
fun MailThreadScreen(ws: Workspace, nav: Nav, id: Long) {
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val ctx = LocalContext.current
    val h24 = android.text.format.DateFormat.is24HourFormat(ctx)
    var detail by remember { mutableStateOf<MailThreadDetail?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var menu by remember { mutableStateOf(false) }
    var snoozing by remember { mutableStateOf(false) }
    var mine by remember { mutableStateOf<Set<String>>(emptySet()) }
    val open = remember { mutableStateListOf<Long>() }

    suspend fun load() {
        try {
            val d = ws.kern.mailThread(id)
            if (detail == null) {
                open.clear()
                open.addAll(d.messages.filter { !it.seen }.map { it.id })
                d.messages.lastOrNull()?.let { if (it.id !in open) open.add(it.id) }
            }
            detail = d
            if (d.thread.unread > 0) runCatching { ws.kern.mailAction(listOf(id), "read") }
        } catch (e: Exception) {
            error = e.message
        }
    }
    LaunchedEffect(id) {
        app.kern.notify.Notifications.cancelMailThread(ctx, id)
        load()
    }
    LaunchedEffect(Unit) {
        runCatching { ws.kern.mailInfo() }.getOrNull()?.let { i ->
            mine = (listOf(i.address) + i.identities.map { it.address }).filter { it.isNotBlank() }.map { it.lowercase() }.toSet()
        }
    }
    var asking by remember { mutableStateOf(false) }
    fun ask() = scope.launch {
        if (asking) return@launch
        asking = true
        try { nav.go("chat/${ws.kern.createChat().id}?mail=$id") } catch (e: Exception) { snack.error(e) }
        asking = false
    }

    var roles by remember { mutableStateOf(MailRoles()) }
    LaunchedEffect(Unit) { runCatching { ws.kern.mailFolders().folders }.getOrNull()?.let { roles = rolesOf(it) } }

    fun act(action: String, done: String, vararg extra: Pair<String, Any?>) = scope.launch {
        try {
            ws.kern.mailAction(listOf(id), action, *extra)
            if (action !in setOf("archive", "trash", "snooze", "spam")) { snack.show(done); load(); return@launch }
            nav.back()
            val undo = inverseOf(MailAct(action), roles) ?: return@launch snack.show(done)
            // On the app's own scope: this screen is gone by the time Undo is tapped.
            snack.scope.launch {
                snack.host.currentSnackbarData?.dismiss()
                val r = snack.host.showSnackbar(done, actionLabel = "Undo", duration = androidx.compose.material3.SnackbarDuration.Short)
                if (r == androidx.compose.material3.SnackbarResult.ActionPerformed) {
                    runCatching { ws.kern.mailAction(listOf(id), undo.action, *undo.extras) }.onFailure { snack.error(it) }
                }
            }
        } catch (e: Exception) { snack.error(e) }
    }

    Column(Modifier.fillMaxSize().background(kern.bg).statusBarsPadding()) {
        val t = detail?.thread
        KTopBar("", onBack = { nav.back() }) {
            if (t != null) {
                IconButton(onClick = { ask() }, enabled = !asking) { Icon(sparkleIcon, "Ask Intelligence about this email", tint = sparkleIcon.tintOr(kern.accent)) }
                IconButton(onClick = { act("archive", "Archived") }) { Icon(Icons.Outlined.Archive, "Archive", tint = kern.text2) }
                IconButton(onClick = { act("trash", "Moved to Trash") }) { Icon(Icons.Outlined.Delete, "Trash", tint = kern.text2) }
                Box {
                    IconButton(onClick = { menu = true }) { Icon(Icons.Outlined.MoreVert, "More", tint = kern.text2) }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        DropdownMenuItem(text = { Text("Mark unread") }, leadingIcon = { Icon(Icons.Outlined.MarkEmailUnread, null) },
                            onClick = {
                                menu = false
                                scope.launch { runCatching { ws.kern.mailAction(listOf(id), "unread") }.onSuccess { nav.back() }.onFailure { snack.error(it) } }
                            })
                        DropdownMenuItem(text = { Text("Snooze…") }, leadingIcon = { Icon(Icons.Outlined.Schedule, null) },
                            onClick = { menu = false; snoozing = true })
                        DropdownMenuItem(text = { Text("Make a task for tomorrow") }, leadingIcon = { Icon(Icons.Outlined.TaskAlt, null) },
                            onClick = {
                                menu = false
                                scope.launch {
                                    try {
                                        ws.kern.mailTask(id, t.subject, LocalDate.now().plusDays(1).toString())
                                        snack.show("Task created")
                                        load()
                                    } catch (e: Exception) { snack.error(e) }
                                }
                            })
                        DropdownMenuItem(text = { Text("Report spam") }, leadingIcon = { Icon(Icons.Outlined.Report, null) },
                            onClick = { menu = false; act("spam", "Moved to Junk") })
                    }
                }
            }
        }
        val d = detail
        when {
            d == null && error == null -> Loading()
            d == null -> ErrorState(error!!) { scope.launch { error = null; load() } }
            else -> LazyColumn(Modifier.fillMaxSize()) {
                item(key = "subject") {
                    Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp, top = 4.dp, bottom = 16.dp), verticalAlignment = Alignment.Top) {
                        Column(Modifier.weight(1f).padding(top = 2.dp)) {
                            Text(d.thread.subject.ifBlank { "(no subject)" }, fontSize = 24.sp, lineHeight = 31.sp, fontWeight = FontWeight(650),
                                letterSpacing = (-0.3).sp, color = kern.text)
                            val summary = threadSummary(d.messages, h24)
                            if (summary.isNotBlank()) Text(summary, fontSize = 12.5.sp, color = kern.text3, modifier = Modifier.padding(top = 8.dp))
                        }
                        val st = d.thread.starred
                        IconButton(onClick = { act(if (st) "unstar" else "star", if (st) "Unstarred" else "Starred") }) {
                            Icon(if (st) Icons.Filled.Star else Icons.Outlined.StarBorder, if (st) "Unstar" else "Star", tint = if (st) kern.yellow else kern.text2,
                                modifier = Modifier.size(26.dp))
                        }
                    }
                }
                d.thread.snoozeUntil?.let { until ->
                    item(key = "snoozed") {
                        Row(Modifier.padding(start = 16.dp, end = 16.dp, bottom = 12.dp).fillMaxWidth()
                            .clip(androidx.compose.foundation.shape.RoundedCornerShape(10.dp)).background(kern.tint(kern.accent))
                            .clickable { snoozing = true }.padding(horizontal = 14.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Outlined.Schedule, null, tint = kern.accent, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(10.dp))
                            Text("Snoozed until " + inSentence(snoozeLabel(until, h24)), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                            Ledger("Change", color = kern.accent)
                        }
                    }
                }
                val risky = d.messages.firstOrNull { !it.fromMe && (it.risk.level == "high" || it.risk.level == "medium") }
                if (risky != null) item(key = "risk") {
                    val tone = if (risky.risk.level == "high") kern.danger else kern.orange
                    Row(Modifier.padding(start = 16.dp, end = 16.dp, bottom = 12.dp).fillMaxWidth()
                        .background(kern.tint(tone), androidx.compose.foundation.shape.RoundedCornerShape(10.dp)).padding(12.dp),
                        verticalAlignment = Alignment.Top) {
                        Icon(Icons.Outlined.GppMaybe, null, tint = tone, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(10.dp))
                        Column {
                            Text(if (risky.risk.level == "high") "This looks like phishing" else "Be careful with this message",
                                fontWeight = FontWeight.SemiBold, color = tone, style = MaterialTheme.typography.bodyMedium)
                            risky.risk.findings.take(3).forEach { f ->
                                Text(f.str("title") ?: f.str("rule") ?: "", style = MaterialTheme.typography.bodySmall, color = kern.text2)
                            }
                        }
                    }
                }
                items(d.tasks.filter { it.source?.kind == "mail" }, key = { "task-" + it.id }) { task ->
                    Row(Modifier.padding(horizontal = 8.dp).fillMaxWidth().clip(androidx.compose.foundation.shape.RoundedCornerShape(8.dp))
                        .clickable { nav.go("tasks?task=${task.id}") }, verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(task.done, onCheckedChange = { done ->
                            scope.launch { runCatching { ws.kern.updateTask(task.id, "done" to done) }; load() }
                        }, colors = CheckboxDefaults.colors(checkedColor = kern.accent))
                        Text(task.title + (task.due?.let { " · due ${app.kern.ui.components.dueLabel(it)}" } ?: ""),
                            style = MaterialTheme.typography.bodyMedium, color = if (task.done) kern.text3 else kern.text)
                    }
                }
                items(d.messages, key = { it.id }) { m ->
                    MessageItem(ws, nav, m, mine, h24, expanded = m.id in open, last = m.id == d.messages.lastOrNull()?.id) { if (m.id in open) open.remove(m.id) else open.add(m.id) }
                }
                item(key = "reply") {
                    val last = d.messages.lastOrNull()
                    if (last != null && last.isDraft) Row(Modifier.fillMaxWidth().padding(16.dp)) {
                        MailPillButton("Edit draft", Icons.Outlined.Edit, Modifier.weight(1f), primary = true) {
                            scope.launch {
                                try { nav.go("mail/compose?draft=${ws.kern.mailDraftOf(last.id).id}") } catch (e: Exception) { snack.error(e) }
                            }
                        }
                    } else if (last != null) Row(Modifier.fillMaxWidth().padding(16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        MailPillButton("Reply", Icons.AutoMirrored.Outlined.Reply, Modifier.weight(1f), primary = true) { nav.go("mail/compose?msg=${last.id}&mode=reply") }
                        if (replyAllHelps(last, mine)) MailPillButton("Reply all", Icons.AutoMirrored.Outlined.ReplyAll, Modifier.weight(1f)) { nav.go("mail/compose?msg=${last.id}&mode=reply_all") }
                        MailPillButton("Forward", Icons.AutoMirrored.Outlined.Forward, Modifier.weight(1f)) { nav.go("mail/compose?msg=${last.id}&mode=forward") }
                    }
                }
                item { Spacer(Modifier.height(32.dp).navigationBarsPadding()) }
            }
        }
    }
    if (snoozing) SnoozeSheet(h24, onDismiss = { snoozing = false }) { at ->
        snoozing = false
        act("snooze", "Snoozed until " + inSentence(snoozeLabel(at, h24)), "until" to at.isoOffset())
    }
}

/** "3 messages · Ada, Grace and you · Nov 3 – 2 hours ago", the web's line under the subject. */
private fun threadSummary(msgs: List<MailMessage>, h24: Boolean): String {
    if (msgs.isEmpty()) return ""
    val people = mutableListOf<String>()
    val seen = HashSet<String>()
    for (m in msgs) {
        if (!seen.add(m.from.addr.lowercase())) continue
        people += if (m.fromMe) "you" else m.from.name.ifBlank { m.from.addr }.split(Regex("[\\s,]+")).first()
    }
    if ("you" in people) { people.remove("you"); people.add("you") }
    val names = if (people.size > 3) "${people.take(2).joinToString(", ")} and ${people.size - 2} others"
        else people.joinToString(", ").replace(Regex(", ([^,]*)$"), " and $1")
    val zone = java.time.ZoneId.systemDefault()
    fun day(iso: String?) = runCatching { ZonedDateTime.parse(iso).withZoneSameInstant(zone).toLocalDate() }.getOrNull()
    val lastLabel = ago(msgs.last().date)
    val span = if (msgs.size > 1 && day(msgs.first().date) != day(msgs.last().date)) "${mailDate(msgs.first().date, h24)} – $lastLabel" else lastLabel
    return listOf(if (msgs.size == 1) "1 message" else "${msgs.size} messages", names, span).filter { it.isNotBlank() }.joinToString("  ·  ")
}

private val PREVIEWABLE = setOf("image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp")

/** One message of a conversation: the web's MessageCard, edge to edge on the phone. */
/** The email's one-time sign-in code, large, with a Copy button (the web's .otp card). */
@Composable
private fun CodeCard(code: String) {
    val k = kern
    val ctx = LocalContext.current
    val snack = LocalSnack.current
    var copied by remember(code) { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { kotlinx.coroutines.delay(2000); copied = false } }
    Row(
        Modifier.padding(start = 16.dp, end = 16.dp, top = 2.dp, bottom = 10.dp).fillMaxWidth()
            .clip(androidx.compose.foundation.shape.RoundedCornerShape(10.dp)).background(k.surface2)
            .padding(start = 14.dp, end = 6.dp, top = 8.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text("Sign-in code", fontSize = 12.sp, lineHeight = 15.sp, color = k.text3)
            Text(code, fontSize = 22.sp, lineHeight = 28.sp, fontWeight = FontWeight.SemiBold, color = k.text,
                fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace, letterSpacing = 3.sp, maxLines = 1,
                modifier = Modifier.semantics { contentDescription = "Code " + code.toList().joinToString(" ") })
        }
        Row(
            Modifier.clip(androidx.compose.foundation.shape.RoundedCornerShape(8.dp)).clickable(onClickLabel = "Copy code") {
                if (!app.kern.notify.CodeClip.copy(ctx, code)) snack.show("Code copied")
                copied = true
            }.padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(if (copied) Icons.Outlined.Check else Icons.Outlined.ContentCopy, null, tint = k.accent, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(6.dp))
            Text(if (copied) "Copied" else "Copy code", color = k.accent, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
private fun MessageItem(ws: Workspace, nav: Nav, m: MailMessage, mine: Set<String>, h24: Boolean, expanded: Boolean, last: Boolean = false, onToggle: () -> Unit) {
    var body by remember(m.id) { mutableStateOf<MailBody?>(null) }
    var failed by remember(m.id) { mutableStateOf(false) }
    var original by remember(m.id) { mutableStateOf(false) }
    var images by remember(m.id) { mutableStateOf(false) }
    var details by remember(m.id) { mutableStateOf(false) }
    var attempt by remember(m.id) { mutableStateOf(0) }
    var sortNote by remember(m.id) { mutableStateOf(m.privateSort) }
    var showSort by remember(m.id) { mutableStateOf(false) }
    val ctx = LocalContext.current
    val k = kern
    // The server fits the email to the theme (no white sheet; dark mail keeps its colors), like the web app.
    val colors = if (original) null else if (k.dark) (if (ctx.app.settings.mailDarkEmails) "dark" else null) else "light"
    LaunchedEffect(m.id, expanded, colors, images, attempt) {
        if (!expanded) return@LaunchedEffect
        failed = false
        body = runCatching { ws.kern.mailBody(m.id, colors, images) }.getOrElse { failed = true; body }
    }
    val files = m.attachments.filter { !it.inline }
    val risk = !m.fromMe && (m.risk.level == "high" || m.risk.level == "medium")
    fun person(a: MailAddr) = if (a.addr.lowercase() in mine) "me" else a.display
    val toLine = "to " + (m.to + m.cc).joinToString(", ") { person(it) }.ifBlank { "undisclosed recipients" }

    Column(Modifier.fillMaxWidth()) {
        // Who sent it, on a rounded card; the email itself reads below it at full width.
        Row(
            Modifier.padding(start = 12.dp, end = 12.dp, top = 4.dp, bottom = if (expanded) 10.dp else 4.dp).fillMaxWidth()
                .clip(RoundedCornerShape(20.dp)).background(cardColor(k)).clickable(onClick = onToggle)
                .padding(start = 14.dp, end = if (expanded) 4.dp else 16.dp, top = 12.dp, bottom = 12.dp),
            verticalAlignment = if (expanded) Alignment.Top else Alignment.CenterVertically,
        ) {
            // Tapping the picture opens their contact.
            val scope = rememberCoroutineScope()
            val snack = LocalSnack.current
            MailAvatar(m.from, want = expanded && !m.fromMe, modifier = Modifier.clip(CircleShape).clickable(onClickLabel = "Open contact") {
                scope.launch {
                    try {
                        val id = ws.kern.mailSender(m.from.addr).contactId
                        if (id != null) nav.go("mail/contact/$id") else snack.show("No contact for this address.")
                    } catch (e: Exception) { snack.error(e) }
                }
            })
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f).padding(top = 1.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(m.from.display.ifBlank { "(unknown sender)" }, fontWeight = FontWeight.SemiBold, fontSize = 14.5.sp, color = k.text,
                        maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                    if (risk) {
                        Spacer(Modifier.width(6.dp))
                        Ledger(if (m.risk.level == "high") "High risk" else "Suspicious", color = if (m.risk.level == "high") k.danger else k.orange)
                    }
                    if (m.isDraft) {
                        Spacer(Modifier.width(6.dp))
                        Ledger("Draft", color = k.danger)
                    }
                }
                if (expanded) {
                    if (m.from.name.isNotBlank()) Text(m.from.addr, fontSize = 12.5.sp, color = k.text3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Row(Modifier.clip(androidx.compose.foundation.shape.RoundedCornerShape(6.dp)).clickable { details = !details }.padding(vertical = 2.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        Text(toLine, fontSize = 12.5.sp, color = k.text3, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                        Icon(if (details) Icons.Outlined.ExpandLess else Icons.Outlined.ExpandMore, if (details) "Hide details" else "Show details",
                            tint = k.text3, modifier = Modifier.size(16.dp))
                    }
                } else {
                    Text(m.snippet, fontSize = 13.sp, color = k.text3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            Spacer(Modifier.width(8.dp))
            if (expanded) {
                Text(mailDate(m.date, h24), fontSize = 11.5.sp, color = k.text3, modifier = Modifier.padding(top = 3.dp))
                Box(Modifier.size(36.dp).clip(CircleShape).clickable { nav.go("mail/compose?msg=${m.id}&mode=reply") }, contentAlignment = Alignment.Center) {
                    Icon(Icons.AutoMirrored.Outlined.Reply, "Reply", tint = k.text2, modifier = Modifier.size(18.dp))
                }
                sortNote?.takeIf { showSort }?.let { note ->
                    PrivateSortDialog(ws, m, note, onDismiss = { showSort = false }, onSorted = { sortNote = it })
                }
            } else {
                if (files.isNotEmpty()) {
                    Icon(Icons.Outlined.AttachFile, null, tint = k.text3, modifier = Modifier.padding(top = 2.dp, end = 4.dp).size(14.dp))
                }
                Text(mailDate(m.date, h24), fontSize = 11.5.sp, color = k.text3, modifier = Modifier.padding(top = 2.dp))
            }
        }
        if (expanded) {
            if (details) MessageDetails(m, Modifier.padding(start = 16.dp, end = 16.dp, bottom = 10.dp))
            m.code?.takeIf { !m.fromMe && m.risk.level != "high" }?.let { CodeCard(it) }
            val b = body
            when {
                failed && b == null -> Row(Modifier.padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Couldn't load this message.", color = k.danger, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                    app.kern.ui.components.TextAction("Retry") { attempt++ }
                }
                b == null -> Column(Modifier.padding(start = 16.dp, end = 16.dp, top = 6.dp, bottom = 18.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                    listOf(0.88f, 0.75f, 0.52f).forEach { w ->
                        Box(Modifier.fillMaxWidth(w).height(10.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(5.dp)).background(k.surface2))
                    }
                }
                else -> {
                    if (b.remoteImages > 0 && !b.imagesLoaded) {
                        Row(Modifier.padding(start = 16.dp, end = 16.dp, top = 2.dp, bottom = 8.dp).fillMaxWidth()
                            .clip(androidx.compose.foundation.shape.RoundedCornerShape(8.dp)).background(k.surface2)
                            .padding(start = 12.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
                            verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Outlined.Image, null, tint = k.text2, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(8.dp))
                            Text("${b.remoteImages} remote image${if (b.remoteImages == 1) "" else "s"} blocked to protect your privacy.",
                                fontSize = 12.5.sp, lineHeight = 16.sp, color = k.text2, modifier = Modifier.weight(1f))
                            Text("Load images", color = k.accent, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                                modifier = Modifier.clip(androidx.compose.foundation.shape.RoundedCornerShape(6.dp)).clickable { images = true }
                                    .padding(horizontal = 10.dp, vertical = 8.dp))
                        }
                    }
                    val blank = b.html == null && (b.text ?: "").isBlank()
                    if (blank && files.isEmpty()) Text("No message text.", style = MaterialTheme.typography.bodySmall, color = k.text3,
                        modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 12.dp))
                    else if (!blank) EmailView(b, original = original)
                    if (files.isNotEmpty()) Attachments(m, files)
                    // What the message's own menu used to hold, in the open (the top bar's menu is the only one), as
                    // small outlined chips in one row with the message's edge, so they read apart from the big round
                    // Reply / Forward buttons under the last message.
                    val recolor = b.html != null && (original || b.colors in setOf("adapted", "dark", "light"))
                    if (!last || recolor || sortNote != null) {
                        androidx.compose.foundation.layout.FlowRow(
                            Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 4.dp),
                            horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            // The last message's Reply all and Forward are the round buttons under the conversation.
                            if (!last) {
                                if (replyAllHelps(m, mine)) MailActionChip("Reply all", Icons.AutoMirrored.Outlined.ReplyAll) { nav.go("mail/compose?msg=${m.id}&mode=reply_all") }
                                MailActionChip("Forward", Icons.AutoMirrored.Outlined.Forward) { nav.go("mail/compose?msg=${m.id}&mode=forward") }
                            }
                            if (recolor) MailActionChip(if (original) "Fit colors to theme" else "Original colors", Icons.Outlined.Palette) { original = !original }
                            if (sortNote != null) MailActionChip("Why it's here", Icons.Outlined.AutoAwesome) { showSort = true }
                        }
                    }
                    Spacer(Modifier.height(8.dp))
                }
            }
        }
    }
}

@Composable
private fun MessageDetails(m: MailMessage, modifier: Modifier = Modifier) {
    val k = kern
    fun full(a: MailAddr) = if (a.name.isBlank()) a.addr else "${a.name} <${a.addr}>"
    val rows = buildList {
        add("From" to full(m.from))
        if (m.replyTo.isNotEmpty()) add("Reply-To" to m.replyTo.joinToString(", ") { it.addr })
        if (m.to.isNotEmpty()) add("To" to m.to.joinToString(", ") { full(it) })
        if (m.cc.isNotEmpty()) add("Cc" to m.cc.joinToString(", ") { it.addr })
        val whenText = runCatching {
            ZonedDateTime.parse(m.date).withZoneSameInstant(java.time.ZoneId.systemDefault())
                .format(java.time.format.DateTimeFormatter.ofLocalizedDateTime(java.time.format.FormatStyle.MEDIUM, java.time.format.FormatStyle.SHORT))
        }.getOrNull()
        if (whenText != null) add("Date" to "$whenText (${ago(m.date)})")
    }
    Column(modifier.fillMaxWidth().clip(androidx.compose.foundation.shape.RoundedCornerShape(8.dp)).background(k.surface2).padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp)) {
        rows.forEach { (label, value) ->
            Row {
                Text(label, fontSize = 12.5.sp, color = k.text3, modifier = Modifier.width(72.dp))
                Text(value, fontSize = 12.5.sp, color = k.text, modifier = Modifier.weight(1f))
            }
        }
    }
}

/** Files on a message: a thumbnail for pictures, the type for the rest; tap opens it in another app. */
@Composable
private fun Attachments(m: MailMessage, files: List<app.kern.data.MailAttachment>) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val k = kern
    var opening by remember { mutableStateOf<Long?>(null) }
    val base = ctx.app.api.mailBase
    androidx.compose.foundation.layout.FlowRow(
        Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 4.dp, bottom = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        files.forEach { a ->
            val shape = androidx.compose.foundation.shape.RoundedCornerShape(10.dp)
            Row(
                Modifier.widthIn(max = 280.dp).clip(shape).border(1.dp, k.border, shape)
                    .clickable(enabled = opening == null) {
                        opening = a.id
                        scope.launch {
                            try { openAttachment(ctx, m.id, a) } catch (e: Exception) { snack.error(e) }
                            opening = null
                        }
                    }
                    .padding(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.size(40.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(6.dp)).background(k.surface2), contentAlignment = Alignment.Center) {
                    if (a.contentType.lowercase() in PREVIEWABLE) {
                        coil.compose.AsyncImage(model = "$base/api/mail/messages/${m.id}/attachments/${a.id}?inline=1", contentDescription = null,
                            contentScale = androidx.compose.ui.layout.ContentScale.Crop, modifier = Modifier.fillMaxSize())
                    } else {
                        Text(a.filename.substringAfterLast('.', "file").take(4).uppercase(), fontSize = 10.sp, fontWeight = FontWeight.SemiBold, color = k.text2)
                    }
                }
                Spacer(Modifier.width(10.dp))
                Column(Modifier.padding(end = 8.dp)) {
                    Text(a.filename.ifBlank { "attachment" }, fontSize = 13.sp, color = k.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(if (opening == a.id) "Opening…" else app.kern.ui.components.bytes(a.size), fontSize = 11.5.sp, color = k.text3)
                }
            }
        }
    }
}

/** Downloads an attachment into the app's cache and hands it to whichever app opens that type. */
private suspend fun openAttachment(ctx: android.content.Context, message: Long, a: app.kern.data.MailAttachment) {
    val api = ctx.app.api
    val file = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
        val dir = java.io.File(ctx.cacheDir, "mail/$message-${a.id}").apply { mkdirs() }
        val name = a.filename.replace(Regex("[\\\\/:*?\"<>|\\p{Cntrl}]"), "_").trim().trimStart('.').ifBlank { "attachment" }.take(120)
        val f = java.io.File(dir, name)
        if (!f.exists() || f.length() == 0L) {
            val req = okhttp3.Request.Builder().url("${api.mailBase}/api/mail/messages/$message/attachments/${a.id}").build()
            try {
                api.http.newCall(req).execute().use { r ->
                    if (!r.isSuccessful) throw ApiError(r.code, "Couldn't download ${a.filename}.")
                    val tmp = java.io.File(dir, "$name.part")
                    r.body!!.byteStream().use { input -> tmp.outputStream().use { input.copyTo(it) } }
                    tmp.renameTo(f)
                }
            } catch (e: java.io.IOException) {
                throw ApiError(0, "Cannot reach the server.")
            }
        }
        f
    }
    val uri = androidx.core.content.FileProvider.getUriForFile(ctx, ctx.packageName + ".files", file)
    val type = a.contentType.lowercase().ifBlank { null }
        ?: android.webkit.MimeTypeMap.getSingleton().getMimeTypeFromExtension(file.extension.lowercase()) ?: "application/octet-stream"
    val view = Intent(Intent.ACTION_VIEW).setDataAndType(uri, type)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    try {
        ctx.startActivity(view)
    } catch (e: android.content.ActivityNotFoundException) {
        throw ApiError(0, "No app on this phone opens ${a.filename}.")
    }
}

/**
 * SECURITY (read carefully): the email's HTML has already been sanitized by the server
 * (backend/mail/sanitize.py), which also rewrote every picture to Kern's own address: inline
 * attachments, and remote images only through the signed image proxy once they're allowed.
 * On top of that this WebView runs no JavaScript and reads no files, the page's CSP allows
 * images only from the Kern server and data:, and every request the page makes goes through
 * [shouldInterceptRequest]: only GETs for /api/mail/img and a message's attachments on the
 * Kern server are answered (with the app's session, raster images only); everything else gets
 * an empty 403. Links open only in the browser, only for http(s) and mailto.
 */
@Composable
private fun EmailView(b: MailBody, original: Boolean = false) {
    val ctx = LocalContext.current
    val k = kern
    val api = ctx.app.api
    val server = remember(api.mailBase) { runCatching { android.net.Uri.parse(api.mailBase) }.getOrNull() }
    val origin = server?.let { "${it.scheme}://${it.encodedAuthority}" } ?: ""
    val prefix = server?.encodedPath?.trimEnd('/') ?: ""
    // Plain text keeps its line breaks, tabs and runs of spaces (pre-wrap); text laid out in columns
    // with tabs or spaces is shown in a monospace font so the columns still line up.
    val inner = b.html ?: run {
        val text = b.textHtml ?: android.text.Html.escapeHtml(b.text ?: "")
        "<div class=\"kern-plain${if (looksAligned(b.text ?: "")) " kern-mono" else ""}\">$text</div>"
    }
    fun hex(c: androidx.compose.ui.graphics.Color) = String.format("#%06X", 0xFFFFFF and c.toArgb())
    // The email sits on the app's own background: the server already fitted its colors to the theme
    // (backend/mail/colors.py), so nothing is inverted here. Original colors: as sent, on white.
    val asSent = original && b.html != null
    val bg = if (asSent) "#ffffff" else "transparent"
    val fg = if (asSent) "#222222" else hex(k.text)
    val link = if (asSent || !k.dark) "#2f4ad0" else "#8ab4f8"
    val quote = if (asSent) "#c9c9cf" else hex(k.borderStrong)
    val muted = if (asSent) "#555555" else hex(k.text2)
    val scheme = if (k.dark && !asSent) "dark" else "light"
    // Edge to edge: HTML mail gets a narrow margin (newsletters bring their own), plain text the app's 16.
    val pad = when {
        asSent -> "12px 12px 14px"
        b.html != null -> "2px 12px 12px"
        else -> "2px 16px 12px"
    }
    // The email lays out at its own width (no forced widths or fixed table layout: those squeezed
    // columns into slivers), then a newsletter wider than the phone is scaled down to fit (zoom),
    // the way Gmail shows it. overflow-wrap:break-word (not "anywhere") lets table cells keep the
    // width of their words.
    fun page(zoom: Float) = """<!doctype html><html style="color-scheme:$scheme${if (zoom < 1f) ";zoom:$zoom" else ""}"><head><meta charset="utf-8">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src $origin data:; style-src 'unsafe-inline'; font-src data:; form-action 'none'; base-uri 'none'">
        <meta name="color-scheme" content="$scheme">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <meta name="referrer" content="no-referrer">
        <style>html,body{margin:0;background:$bg;color:$fg}
        body{padding:$pad!important;font:15px/1.55 sans-serif;overflow-wrap:break-word}
        img{max-width:100%;height:auto}pre{white-space:pre-wrap}img:not([src]){display:none!important}
        a{overflow-wrap:anywhere}
        .kern-plain{white-space:pre-wrap;tab-size:8;overflow-wrap:anywhere}
        .kern-mono{font:13.5px/1.5 monospace}
        blockquote{margin:0 0 0 .6em;padding-left:.8em;border-left:2px solid $quote;color:$muted}a{color:$link}</style>
        </head><body>$inner</body></html>"""
    val attachment = remember { Regex("^/api/mail/messages/\\d+/attachments/\\d+$") }
    key(page(1f)) {
        var zoom by remember { mutableFloatStateOf(1f) }
        var fits by remember { mutableIntStateOf(0) }
        // Bumped on every (re)load of the page: a measurement scheduled for an earlier page is ignored, so a late
        // callback can't read the old layout and shrink the email again and again into a thin column.
        var generation by remember { mutableIntStateOf(0) }
        // A WebView in a lazy list is measured with no height limit, and Compose never measures it
        // again when the page lays out later: the email came out empty or cut short. So the view
        // is sized from the page's own content height, read after the page (and its pictures) load.
        var heightPx by remember { mutableIntStateOf(0) }
        var pendingLink by remember { mutableStateOf<String?>(null) }
        val density = LocalDensity.current.density
        pendingLink?.let { url ->
            LinkConfirm(url, onBack = { pendingLink = null }, onContinue = {
                pendingLink = null
                runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
            })
        }
        // Read the page's height again whenever it may have grown: as it lays out, and as each picture
        // finishes loading (a picture has no height until then, so the page gets taller).
        // Also scale a page wider than the phone down to fit, from its natural width (what it measures at
        // zoom 1), never by shrinking the current zoom again: a measurement of the page as it was before the
        // last zoom would shrink it twice and leave the email a thin column. 0.3 is the floor, as before.
        fun measure(v: WebView, gen: Int) {
            if (gen != generation) return
            heightPx = (v.contentHeight * v.scale).toInt()
            val wide = (v as? MailWebView)?.contentWidth() ?: 0
            if (v.width > 0 && wide > v.width + 4 && fits < 3 && zoom > 0.3f) {
                fits++
                val natural = wide / zoom // the width at zoom 1
                val next = maxOf(0.3f, minOf(1f, v.width / natural))
                if (next < zoom - 0.02f) {
                    zoom = next
                    generation++
                    v.loadDataWithBaseURL(if (origin.isNotEmpty()) "$origin/" else null, page(zoom), "text/html", "utf-8", null)
                }
            }
        }
        AndroidView(factory = { c ->
            MailWebView(c).apply {
                settings.javaScriptEnabled = false
                settings.allowFileAccess = false
                settings.allowContentAccess = false
                settings.domStorageEnabled = false
                settings.loadsImagesAutomatically = true
                // Lay the email out at the phone's width (the page's viewport tag says so); without this the
                // WebView kept a wider layout, so wide newsletters ran off the right edge.
                settings.useWideViewPort = true
                settings.loadWithOverviewMode = true
                settings.textZoom = 100
                isVerticalScrollBarEnabled = false
                isHorizontalScrollBarEnabled = false
                setBackgroundColor(if (asSent) android.graphics.Color.WHITE else android.graphics.Color.TRANSPARENT)
                webViewClient = object : WebViewClient() {
                    override fun onPageFinished(view: WebView, url: String?) {
                        val gen = generation
                        measure(view, gen)
                        listOf(300L, 900L, 2000L, 4000L).forEach { view.postDelayed({ measure(view, gen) }, it) }
                    }

                    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                        val u = request.url
                        // Never open straight away: the person sees where it goes first (the text of a link can lie).
                        if (u.scheme in setOf("http", "https", "mailto")) pendingLink = u.toString()
                        return true
                    }

                    override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): android.webkit.WebResourceResponse? {
                        val u = request.url
                        // The email page itself (loadDataWithBaseURL below) arrives here as a data: main frame.
                        if (request.isForMainFrame && u.scheme == "data") return null
                        val path = (u.encodedPath ?: "").let { p -> if (prefix.isNotEmpty() && p.startsWith("$prefix/")) p.removePrefix(prefix) else p }
                        val ours = server != null && request.method == "GET" && sameServer(u, server) &&
                            (path == "/api/mail/img" || attachment.matches(path))
                        if (!ours) {
                            android.util.Log.w("KernMail", "picture refused (not Kern's): ${u.scheme}://${u.host}${u.encodedPath}")
                            return refused()
                        }
                        return try {
                            val url = api.mailBase + path + (u.encodedQuery?.let { "?$it" } ?: "")
                            val res = api.imageHttp.newCall(okhttp3.Request.Builder().url(url).header("Accept", "image/*").build()).execute()
                            var type = res.header("Content-Type")?.substringBefore(';')?.trim()?.lowercase() ?: ""
                            // Inline pictures attached with a generic type: trust the bytes, like a browser does.
                            if (res.isSuccessful && !type.startsWith("image/")) type = sniffImage(res.peekBody(16).bytes()) ?: type
                            if (!res.isSuccessful || !type.startsWith("image/") || type.contains("svg")) {
                                android.util.Log.w("KernMail", "picture failed: HTTP ${res.code} $type for $path")
                                res.close(); refused()
                            } else {
                                // Measure again once the WebView has read the picture (it closes the stream then).
                                val picture = object : java.io.FilterInputStream(res.body!!.byteStream()) {
                                    override fun close() {
                                        super.close()
                                        val gen = generation
                                        view.postDelayed({ measure(view, gen) }, 100)
                                    }
                                }
                                android.webkit.WebResourceResponse(type, null, picture)
                            }
                        } catch (e: Exception) {
                            android.util.Log.w("KernMail", "picture failed: $path", e)
                            refused()
                        }
                    }
                }
                loadDataWithBaseURL(if (origin.isNotEmpty()) "$origin/" else null, page(zoom), "text/html", "utf-8", null)
            }
        }, modifier = Modifier.fillMaxWidth().height(if (heightPx > 0) (heightPx / density).dp else 120.dp),
            // Free the renderer when the message leaves the screen (a long conversation holds many).
            onRelease = { it.stopLoading(); it.destroy() })
    }
}

/** Shown before a link in an email opens: its real destination (host first), then Continue or Back. */
@Composable
private fun LinkConfirm(url: String, onBack: () -> Unit, onContinue: () -> Unit) {
    val k = kern
    val uri = android.net.Uri.parse(url)
    val mail = uri.scheme == "mailto"
    val host = if (mail) uri.schemeSpecificPart.substringBefore('?') else (uri.host ?: url)
    androidx.compose.material3.AlertDialog(
        onDismissRequest = onBack,
        containerColor = k.surface,
        title = { Text(if (mail) "Write to this address?" else "Open this link?") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(host, fontWeight = FontWeight.SemiBold, fontSize = 16.sp, color = k.text)
                if (!mail) Text(url.take(600) + if (url.length > 600) "…" else "", fontSize = 12.5.sp, lineHeight = 17.sp, color = k.text2,
                    modifier = Modifier.heightIn(max = 160.dp).verticalScroll(rememberScrollState()))
                if (uri.scheme == "http") Text("Not encrypted (http).", fontSize = 12.5.sp, color = k.danger)
            }
        },
        confirmButton = { androidx.compose.material3.TextButton(onClick = onContinue) { Text("Continue", color = k.accent) } },
        dismissButton = { androidx.compose.material3.TextButton(onClick = onBack) { Text("Back", color = k.text2) } },
    )
}

/** Where the private model put this message and why, with the owner's way to teach it (the web's "Why it was sorted here…"). */
@Composable
private fun PrivateSortDialog(ws: Workspace, m: MailMessage, note: PrivateSort, onDismiss: () -> Unit, onSorted: (PrivateSort) -> Unit) {
    val k = kern
    val scope = rememberCoroutineScope()
    var text by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf("") }
    var result by remember { mutableStateOf<PrivateFeedback?>(null) }
    val junk = note.verdict == "junk"
    val headline = when (note.verdict) {
        "junk" -> "Moved to Junk"
        "unclear" -> "Could not decide, so it stayed in the Inbox"
        else -> "Kept in the Inbox"
    }
    fun send() {
        busy = true
        error = ""
        scope.launch {
            runCatching { ws.kern.mailPrivateFeedback(m.id, text.trim()) }
                .onSuccess { r ->
                    result = r
                    r.verdict?.let { onSorted(note.copy(verdict = it, reason = r.reason, by = "model")) }
                }
                .onFailure { error = it.message ?: "Couldn't save that." }
            busy = false
        }
    }
    androidx.compose.material3.AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = k.surface,
        title = { Text(if (note.by == "rules") "Built-in filter" else "Private model") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(if (junk) Icons.Outlined.GppMaybe else Icons.Outlined.Shield, null,
                        tint = if (junk) k.danger else k.accent, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(headline, fontWeight = FontWeight.SemiBold, color = k.text)
                }
                Text(note.reason.ifBlank { "It gave no reason." }, color = k.text2, fontSize = 14.sp, lineHeight = 20.sp)
                note.tab?.let { tab ->
                    Text("In the $tab tab", fontWeight = FontWeight.SemiBold, color = k.text)
                    Text(note.tabReason.ifBlank { "No reason was given." } + if (note.tabBy.isNotBlank()) " Decided by ${note.tabBy}." else "",
                        color = k.text2, fontSize = 14.sp, lineHeight = 20.sp)
                }
                val r = result
                if (!note.teach) {
                    Text("Turn on a private model in Mail settings to teach the sorting with your own rules.", color = k.text3, fontSize = 12.sp, lineHeight = 17.sp)
                } else if (r == null) {
                    KField(text, { text = it }, "Tell it what it should know", singleLine = false, minLines = 3,
                        placeholder = if (junk) "e.g. These are my bank statements, always keep them."
                                      else "e.g. I don't use LinkedIn, so their normal emails can go to Junk.")
                    Text("It becomes a rule the model reads before sorting every email, together with who sent this one.",
                        color = k.text3, fontSize = 12.sp, lineHeight = 17.sp)
                    if (error.isNotEmpty()) Text(error, color = k.danger, fontSize = 13.sp)
                } else {
                    when (r.verdict) {
                        "junk" -> Text("Sorted again: moved to Junk. ${r.reason}", color = k.text2, fontSize = 14.sp)
                        "inbox" -> Text("Sorted again: kept in the Inbox. ${r.reason}", color = k.text2, fontSize = 14.sp)
                        else -> Text("The model could not answer just now. The rule applies to the next email it sorts.", color = k.text3, fontSize = 13.sp)
                    }
                    Text("Saved. Your private model reads this before every email from now on:", color = k.text3, fontSize = 12.sp)
                    Text(r.rule, color = k.text, fontSize = 13.sp, lineHeight = 18.sp)
                    Text("Rules learned this way are listed under Settings → Mail → Private model, where you can remove them.",
                        color = k.text3, fontSize = 12.sp, lineHeight = 17.sp)
                }
            }
        },
        confirmButton = {
            if (!note.teach) androidx.compose.material3.TextButton(onClick = onDismiss) { Text("Done", color = k.accent) }
            else if (result == null) androidx.compose.material3.TextButton(onClick = { send() }, enabled = !busy && text.isNotBlank()) {
                Text(if (busy) "Saving…" else "Save feedback", color = k.accent)
            } else androidx.compose.material3.TextButton(onClick = onDismiss) { Text("Done", color = k.accent) }
        },
        dismissButton = {
            if (note.teach && result == null) androidx.compose.material3.TextButton(onClick = onDismiss) { Text("Close", color = k.text2) }
        },
    )
}

/** A WebView that can say how wide its content is (to scale a wide email down to fit). */
private class MailWebView(c: android.content.Context) : WebView(c) {
    fun contentWidth(): Int = computeHorizontalScrollRange()
}

/** Whether [u] is on the Kern server: scheme and host ignoring case, and the same port (default ports filled in). */
internal fun sameServer(u: Uri, server: Uri): Boolean {
    fun port(x: Uri) = if (x.port != -1) x.port else when (x.scheme?.lowercase()) { "https" -> 443; "http" -> 80; else -> -1 }
    return u.scheme.equals(server.scheme, ignoreCase = true) && u.host.equals(server.host, ignoreCase = true) && port(u) == port(server)
}

/** Raster picture type from a file's first bytes (never SVG). */
internal fun sniffImage(b: ByteArray): String? {
    fun at(i: Int, vararg v: Int) = b.size >= i + v.size && v.indices.all { (b[i + it].toInt() and 0xFF) == v[it] }
    return when {
        at(0, 0x89, 0x50, 0x4E, 0x47) -> "image/png"
        at(0, 0xFF, 0xD8, 0xFF) -> "image/jpeg"
        at(0, 0x47, 0x49, 0x46, 0x38) -> "image/gif"
        at(0, 0x52, 0x49, 0x46, 0x46) && at(8, 0x57, 0x45, 0x42, 0x50) -> "image/webp"
        else -> null
    }
}

/** Plain text laid out in columns: a tab, or two or more spaces between words, on several lines. */
internal fun looksAligned(t: String): Boolean =
    t.lineSequence().count { line -> '\t' in line.trimStart() || Regex("\\S {2,}\\S").containsMatchIn(line) } >= 2

private fun refused() =android.webkit.WebResourceResponse("text/plain", "utf-8", 403, "Blocked", emptyMap(), java.io.ByteArrayInputStream(ByteArray(0)))

private fun textToHtml(t: String): String =
    t.trimEnd().split(Regex("\n{2,}")).joinToString("") { p -> "<p>" + android.text.Html.escapeHtml(p).replace("\n", "<br>") + "</p>" }

/** A draft's HTML as text to edit in the phone's plain field. */
private fun htmlToText(html: String): String =
    android.text.Html.fromHtml(html, android.text.Html.FROM_HTML_MODE_COMPACT).toString().replace('\u00A0', ' ').trim()

/** What was typed in a message whose send can still be undone, so Undo brings it back exactly as it was. */
private data class Typed(val to: String, val cc: String, val bcc: String, val subject: String, val text: String,
                         val quoted: String, val signature: String, val from: String)

private val unsent = HashMap<Long, Typed>()

@Composable
fun MailComposeScreen(ws: Workspace, nav: Nav, message: Long? = null, mode: String? = null, draft: Long? = null, recipient: String? = null) {
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    var to by remember { mutableStateOf(recipient.orEmpty()) }
    var cc by remember { mutableStateOf("") }
    var bcc by remember { mutableStateOf("") }
    var copies by remember { mutableStateOf(false) }
    var subject by remember { mutableStateOf("") }
    var text by remember { mutableStateOf("") }
    var quoted by remember { mutableStateOf("") }
    var signature by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var ready by remember { mutableStateOf(message == null && draft == null) }
    var from by remember { mutableStateOf("") }
    var info by remember { mutableStateOf<app.kern.data.MailInfo?>(null) }
    var fromMenu by remember { mutableStateOf(false) }
    var m by remember { mutableStateOf(mode ?: "new") }
    var draftId by remember { mutableStateOf(draft) }
    // A draft opened from the Drafts folder: Discard leaves it there. Its HTML is sent as it was unless the text changed.
    var onServer by remember { mutableStateOf(false) }
    var loadedHtml by remember { mutableStateOf<String?>(null) }
    var loadedText by remember { mutableStateOf("") }
    var leaving by remember { mutableStateOf(false) }
    var asking by remember { mutableStateOf(false) }
    fun typed() = Typed(to, cc, bcc, subject, text, quoted, signature, from)
    // What was there before any typing (a new message starts empty); the signature and quote don't count.
    var start by remember { mutableStateOf(if (message == null && draft == null) Typed(recipient.orEmpty(), "", "", "", "", "", "", "") else null) }
    val changed = ready && start?.let { typed().copy(quoted = "", signature = "") != it.copy(quoted = "", signature = "") } == true

    LaunchedEffect(Unit) { info = runCatching { ws.kern.mailInfo() }.getOrNull() }
    LaunchedEffect(message, mode, draft) {
        if (draft != null) {
            val kept = unsent.remove(draft)
            try {
                val d = ws.kern.mailDraft(draft)
                m = d.mode
                if (kept != null) {
                    to = kept.to; cc = kept.cc; bcc = kept.bcc; subject = kept.subject; text = kept.text
                    quoted = kept.quoted; signature = kept.signature; from = kept.from
                } else {
                    to = addrsText(d.to); cc = addrsText(d.cc); bcc = addrsText(d.bcc); subject = d.subject; from = d.from
                    text = htmlToText(d.bodyHtml)
                    loadedHtml = d.bodyHtml; loadedText = text; onServer = true
                }
                copies = cc.isNotBlank() || bcc.isNotBlank()
            } catch (e: Exception) { snack.error(e) }
            start = typed(); ready = true
            return@LaunchedEffect
        }
        runCatching { ws.kern.api.get<kotlinx.serialization.json.JsonObject>("/mail/preferences") }.getOrNull()?.let { p ->
            val sig = p.str("signature") ?: ""
            val onReplies = p.str("signature_on_replies") != "false"
            if (sig.isNotBlank() && (m == "new" || onReplies)) signature = sig
        }
        if (message != null) {
            try {
                val p = ws.kern.mailPrefill(message, m)
                to = addrsText(p.to); cc = addrsText(p.cc); subject = p.subject; quoted = p.bodyHtml; from = p.from
            } catch (e: Exception) { snack.error(e) }
            start = typed(); ready = true
        }
    }

    fun fields(): app.kern.data.MailDraft {
        val body = loadedHtml?.takeIf { text == loadedText } ?: run {
            val sigHtml = if (signature.isNotBlank()) "<div><br></div><div>-- <br>" + android.text.Html.escapeHtml(signature).replace("\n", "<br>") + "</div>" else ""
            textToHtml(text) + sigHtml + quoted
        }
        return app.kern.data.MailDraft(id = draftId ?: 0, mode = m, to = parseAddrs(to), cc = parseAddrs(cc), bcc = parseAddrs(bcc),
            subject = subject, bodyHtml = body, from = from, inReplyTo = message)
    }

    /** "Sending…" with Undo for as long as the server holds the message back. */
    fun offerUndo(id: Long, seconds: Int) = snack.scope.launch {
        snack.host.currentSnackbarData?.dismiss()
        if (seconds <= 0) { snack.host.showSnackbar("Sending…"); return@launch }
        val r = kotlinx.coroutines.withTimeoutOrNull(seconds * 1000L) {
            snack.host.showSnackbar("Sending…", actionLabel = "Undo", duration = androidx.compose.material3.SnackbarDuration.Indefinite)
        }
        if (r != androidx.compose.material3.SnackbarResult.ActionPerformed) { unsent.remove(id); return@launch }
        try {
            ws.kern.mailUndoSend(id)
            nav.go("mail/compose?draft=$id")
        } catch (e: Exception) {
            unsent.remove(id)
            snack.error(e)
        }
    }

    var noSubject by remember { mutableStateOf(false) }
    fun send(anyway: Boolean = false) = scope.launch {
        val all = parseAddrs(to) + parseAddrs(cc) + parseAddrs(bcc)
        if (all.isEmpty()) { snack.show("Add someone to send it to."); return@launch }
        badAddr(all)?.let { snack.show("“$it” isn't an email address."); return@launch }
        // Like Gmail: a message without a subject is usually a slip, so ask once.
        if (!anyway && subject.isBlank()) { noSubject = true; return@launch }
        busy = true
        try {
            val d = ws.kern.mailSaveDraft(draftId, fields())
            draftId = d.id
            ws.kern.mailSendDraft(d.id)
            val seconds = info?.undoSeconds ?: 0
            if (seconds > 0) unsent[d.id] = typed()
            leaving = true
            nav.back()
            offerUndo(d.id, seconds)
        } catch (e: Exception) {
            snack.error(e)
        } finally { busy = false }
    }

    fun saveAndLeave() = scope.launch {
        busy = true
        try {
            ws.kern.mailSaveDraft(draftId, fields(), toServer = true)
            leaving = true
            nav.back()
            snack.show("Saved to Drafts")
        } catch (e: Exception) {
            snack.error(e)
        } finally { busy = false }
    }

    fun discardAndLeave() {
        val id = draftId
        if (id != null && !onServer) snack.scope.launch { runCatching { ws.kern.mailDeleteDraft(id) } }
        leaving = true
        nav.back()
    }

    fun leave() { if (changed && !leaving) asking = true else nav.back() }
    androidx.activity.compose.BackHandler(enabled = changed && !leaving) { asking = true }

    val k = kern
    val toFocus = remember { FocusRequester() }
    val bodyFocus = remember { FocusRequester() }
    var menu by remember { mutableStateOf(false) }
    var showQuote by remember { mutableStateOf(false) }
    // Like Gmail: a new message starts in To, a reply in the message.
    LaunchedEffect(ready) {
        if (!ready) return@LaunchedEffect
        kotlinx.coroutines.delay(150)
        runCatching { if (to.isBlank()) toFocus.requestFocus() else if (text.isBlank()) bodyFocus.requestFocus() }
    }

    Column(Modifier.fillMaxSize().background(k.bg).statusBarsPadding().imePadding()) {
        KTopBar(when (m) { "reply", "reply_all" -> "Reply"; "forward" -> "Forward"; else -> "New message" }, onBack = { leave() },
            subtitle = if (onServer) "Draft" else null) {
            Box {
                IconButton(onClick = { menu = true }, enabled = ready && !busy) { Icon(Icons.Outlined.MoreVert, "More", tint = k.text2) }
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = k.surface) {
                    DropdownMenuItem(text = { Text("Save draft") }, onClick = { menu = false; saveAndLeave() })
                    DropdownMenuItem(text = { Text(if (onServer) "Discard changes" else "Discard", color = k.danger) }, onClick = { menu = false; discardAndLeave() })
                }
            }
            // Send: a round accent button at the end of the bar.
            androidx.compose.material3.Surface(
                onClick = { send() }, enabled = ready && !busy, shape = CircleShape,
                color = k.accent.copy(alpha = if (ready) 1f else 0.5f), contentColor = k.onAccent,
                modifier = Modifier.padding(start = 2.dp, end = 8.dp).size(44.dp),
            ) {
                Box(contentAlignment = Alignment.Center) {
                    if (busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = k.onAccent)
                    else Icon(Icons.AutoMirrored.Filled.Send, "Send", Modifier.padding(start = 2.dp).size(20.dp))
                }
            }
        }
        Divider()
        if (!ready) Loading() else Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
            val i = info
            if (i != null) {
                val label = i.identities.firstOrNull { it.address.equals(from, true) }?.let { if (it.name.isBlank()) it.address else "${it.name} <${it.address}>" }
                    ?: if (i.fromName.isBlank()) i.address else "${i.fromName} <${i.address}>"
                val pickable = i.identities.isNotEmpty()
                ComposeRow("From", Modifier.then(if (pickable) Modifier.clickable { fromMenu = true } else Modifier)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(label, style = MaterialTheme.typography.bodyLarge, color = k.text, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                        if (pickable) Icon(Icons.Outlined.ExpandMore, null, Modifier.padding(start = 4.dp).size(20.dp), tint = k.text3)
                    }
                    DropdownMenu(expanded = fromMenu, onDismissRequest = { fromMenu = false }, containerColor = k.surface) {
                        DropdownMenuItem(text = { Text(i.address) }, onClick = { from = ""; fromMenu = false })
                        i.identities.forEach { id -> DropdownMenuItem(text = { Text(id.address) }, onClick = { from = id.address; fromMenu = false }) }
                    }
                }
            }
            val showCopies = copies || cc.isNotBlank() || bcc.isNotBlank() || m == "reply_all"
            ComposeRecipients(ws, to, { to = it }, "To", toFocus, trailing = if (showCopies) null else {
                { IconButton(onClick = { copies = true }) { Icon(Icons.Outlined.ExpandMore, "Add Cc and Bcc", tint = k.text3) } }
            })
            if (showCopies) {
                ComposeRecipients(ws, cc, { cc = it }, "Cc")
                ComposeRecipients(ws, bcc, { bcc = it }, "Bcc")
            }
            val focus = LocalFocusManager.current
            Column(Modifier.fillMaxWidth()) {
                ComposeText(subject, { subject = it }, "Subject", MaterialTheme.typography.bodyLarge.copy(fontWeight = FontWeight(550)),
                    Modifier.padding(horizontal = 16.dp, vertical = 16.dp), singleLine = true,
                    keyboard = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences, imeAction = ImeAction.Next),
                    actions = KeyboardActions(onNext = { focus.moveFocus(FocusDirection.Down) }))
                Divider()
            }
            ComposeText(text, { text = it }, "Compose email", MaterialTheme.typography.bodyLarge,
                Modifier.focusRequester(bodyFocus).heightIn(min = 220.dp).padding(horizontal = 16.dp, vertical = 16.dp),
                keyboard = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences))
            if (signature.isNotBlank()) Text("-- \n$signature", style = MaterialTheme.typography.bodyMedium, color = k.text3,
                modifier = Modifier.padding(horizontal = 16.dp).padding(bottom = 12.dp))
            if (quoted.isNotBlank()) Column(Modifier.padding(horizontal = 16.dp).padding(bottom = 12.dp)) {
                // Gmail's "•••": the earlier message goes out with the reply, shown here only on a tap.
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("•••", style = MaterialTheme.typography.labelLarge, color = k.text2,
                        modifier = Modifier.clip(RoundedCornerShape(6.dp)).background(k.surface2).border(1.dp, k.border, RoundedCornerShape(6.dp))
                            .clickable { showQuote = !showQuote }.padding(horizontal = 10.dp, vertical = 2.dp))
                    Spacer(Modifier.width(10.dp))
                    Text(if (m == "forward") "Forwarded message" else "Earlier message", style = MaterialTheme.typography.bodySmall, color = k.text3)
                }
                if (showQuote) {
                    val q = remember(quoted) { htmlToText(quoted) }
                    Row(Modifier.padding(top = 10.dp).height(androidx.compose.foundation.layout.IntrinsicSize.Min)) {
                        Box(Modifier.width(2.dp).fillMaxHeight().background(k.borderStrong))
                        Spacer(Modifier.width(10.dp))
                        Text(q, style = MaterialTheme.typography.bodyMedium, color = k.text2)
                    }
                }
            }
            Spacer(Modifier.height(32.dp).navigationBarsPadding())
        }
    }
    if (asking) androidx.compose.material3.AlertDialog(
        onDismissRequest = { asking = false },
        containerColor = kern.surface,
        title = { Text(if (onServer) "Keep your changes?" else "Keep this message?") },
        text = { Text("Saved drafts are in Drafts, here and on the web.", color = kern.text2) },
        confirmButton = { androidx.compose.material3.TextButton(onClick = { asking = false; saveAndLeave() }) { Text("Save draft", color = kern.accent) } },
        dismissButton = { androidx.compose.material3.TextButton(onClick = { asking = false; discardAndLeave() }) { Text("Discard", color = kern.danger) } },
    )
    if (noSubject) androidx.compose.material3.AlertDialog(
        onDismissRequest = { noSubject = false },
        containerColor = kern.surface,
        title = { Text("Send without a subject?") },
        text = { Text("It goes out with an empty subject line.", color = kern.text2) },
        confirmButton = { androidx.compose.material3.TextButton(onClick = { noSubject = false; send(anyway = true) }) { Text("Send", color = kern.accent) } },
        dismissButton = { androidx.compose.material3.TextButton(onClick = { noSubject = false }) { Text("Cancel", color = kern.text2) } },
    )
}


/** One flat line of the compose sheet, Gmail-style: a quiet label, the field, a hairline under it. */
@Composable
private fun ComposeRow(label: String, modifier: Modifier = Modifier, trailing: (@Composable () -> Unit)? = null, content: @Composable () -> Unit) {
    val k = kern
    Column(Modifier.fillMaxWidth()) {
        Row(modifier.fillMaxWidth().heightIn(min = 52.dp).padding(start = 16.dp, end = if (trailing != null) 4.dp else 16.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Text(label, style = MaterialTheme.typography.bodyMedium, color = k.text3, maxLines = 1,
                modifier = Modifier.widthIn(min = 48.dp).padding(end = 8.dp)) // room after "From" at large text sizes
            Box(Modifier.weight(1f).padding(vertical = 8.dp)) { content() }
            trailing?.invoke()
        }
        Divider()
    }
}

/** A field with no box around it: the text and a placeholder, nothing else. */
@Composable
private fun ComposeText(
    value: String, onChange: (String) -> Unit, placeholder: String, style: androidx.compose.ui.text.TextStyle, modifier: Modifier = Modifier,
    singleLine: Boolean = false, keyboard: KeyboardOptions = KeyboardOptions.Default, actions: KeyboardActions = KeyboardActions.Default,
) {
    val k = kern
    BasicTextField(
        value = value, onValueChange = onChange, singleLine = singleLine,
        textStyle = style.copy(color = k.text), cursorBrush = SolidColor(k.accent),
        keyboardOptions = keyboard, keyboardActions = actions,
        modifier = modifier.fillMaxWidth(),
        decorationBox = { inner ->
            Box {
                if (value.isEmpty()) Text(placeholder, style = style, color = k.text3, maxLines = 1)
                inner()
            }
        },
    )
}

/** [base] with [t] after it, a comma between them. */
private fun joinRecipient(base: String, t: String): String = when {
    t.isEmpty() -> base
    base.isBlank() -> t
    base.trimEnd().endsWith(',') || base.trimEnd().endsWith(';') -> base.trimEnd() + " " + t
    else -> base.trimEnd() + ", " + t
}

/**
 * To, Cc or Bcc as chips, with a box at the end for the next address. The line stays the plain
 * `a, "Doe, Jane" <b@x.org>, c` string that drafts and sending use; chips are only how it's drawn.
 * What's in the box is the end of that string, so nothing is lost if it never becomes a chip.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ComposeRecipients(
    ws: Workspace, value: String, onChange: (String) -> Unit, label: String,
    focus: FocusRequester = remember { FocusRequester() }, trailing: (@Composable () -> Unit)? = null,
) {
    val k = kern
    val focusManager = LocalFocusManager.current
    var field by remember { mutableStateOf(TextFieldValue("")) }
    // The box holds the end of the line only while the line still ends with it (a draft loading in resets it).
    if (field.text.isNotEmpty() && !value.endsWith(field.text)) field = TextFieldValue("")
    val typed = field.text
    val chipsText = value.dropLast(typed.length)
    val chips = remember(chipsText) { parseAddrs(chipsText) }
    var focused by remember { mutableStateOf(false) }
    var found by remember { mutableStateOf<List<app.kern.data.MailSuggestion>>(emptyList()) }
    val query = typed.trim()

    LaunchedEffect(query, focused) {
        if (!focused || query.length < 2) { found = emptyList(); return@LaunchedEffect }
        kotlinx.coroutines.delay(200)
        val entered = chips.map { it.addr.lowercase() }.toSet()
        found = try {
            ws.kern.mailSuggest(query).filter { it.addr.lowercase() !in entered && !it.addr.equals(query, true) }.take(5)
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (_: Exception) { emptyList() }
    }

    /** Whatever is in the box becomes a chip: the line already has it, so only the box empties. */
    fun commit() { if (typed.isNotEmpty()) field = TextFieldValue("") }
    fun edit(v: TextFieldValue) {
        val t = v.text
        val done = t.endsWith(',') || t.endsWith(';') || (t.endsWith(' ') && t.isNotBlank() && badAddr(parseAddrs(t)) == null)
        if (done) {
            val clean = t.trim().trimEnd(',', ';').trim()
            field = TextFieldValue("")
            onChange(if (clean.isEmpty()) chipsText else joinRecipient(chipsText, clean))
        } else {
            field = v
            onChange(joinRecipient(chipsText, t).let { if (t.isEmpty()) chipsText else it })
        }
    }
    fun remove(i: Int) {
        val rest = chips.filterIndexed { j, _ -> j != i }
        onChange(joinRecipient(if (rest.isEmpty()) "" else addrsText(rest), typed))
    }
    fun pick(a: MailAddr) {
        field = TextFieldValue("")
        found = emptyList()
        onChange(joinRecipient(chipsText, addrsText(listOf(a))))
    }

    Column(Modifier.fillMaxWidth()) {
        Row(Modifier.fillMaxWidth().heightIn(min = 52.dp)
            .clickable(interactionSource = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }, indication = null) { runCatching { focus.requestFocus() } }
            .padding(start = 16.dp, end = if (trailing != null) 4.dp else 16.dp),
            verticalAlignment = Alignment.Top) {
            // Top-aligned with the first line of chips, as the lines wrap.
            Text(label, style = MaterialTheme.typography.bodyMedium, color = k.text3, modifier = Modifier.width(48.dp).padding(top = 16.dp))
            FlowRow(Modifier.weight(1f).padding(vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)) {
                chips.forEachIndexed { i, a -> RecipientChip(a) { remove(i) } }
                BasicTextField(
                    value = field, onValueChange = { edit(it) }, singleLine = true,
                    textStyle = MaterialTheme.typography.bodyLarge.copy(color = k.text), cursorBrush = SolidColor(k.accent),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email, imeAction = ImeAction.Next),
                    keyboardActions = KeyboardActions(onNext = {
                        if (found.isNotEmpty() && query.isNotEmpty()) pick(found.first().let { MailAddr(it.name, it.addr) })
                        else { commit(); focusManager.moveFocus(FocusDirection.Down) }
                    }),
                    // Room to type only while typing, so an idle box doesn't push itself onto a line of its own.
                    modifier = Modifier.weight(1f).widthIn(min = if (focused || typed.isNotEmpty()) 120.dp else 8.dp).height(32.dp).focusRequester(focus)
                        .onFocusChanged { val was = focused; focused = it.isFocused; if (was && !it.isFocused) commit() },
                    decorationBox = { inner -> Box(contentAlignment = Alignment.CenterStart) { inner() } },
                )
            }
            if (trailing != null) Box(Modifier.padding(top = 2.dp)) { trailing() }
        }
        found.forEach { s ->
            val who = MailAddr(s.name, s.addr)
            Row(Modifier.fillMaxWidth().clickable { pick(who) }.padding(start = 64.dp, end = 16.dp, top = 8.dp, bottom = 8.dp),
                verticalAlignment = Alignment.CenterVertically) {
                MailAvatar(who, 32.dp)
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text(who.display, style = MaterialTheme.typography.bodyMedium, color = k.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(s.addr, style = MaterialTheme.typography.bodySmall, color = k.text3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        Divider()
    }
}

/** One recipient: their picture and name in a pill, × to take them off. Red when it isn't an address. */
@Composable
private fun RecipientChip(a: MailAddr, onRemove: () -> Unit) {
    val k = kern
    val bad = badAddr(listOf(a)) != null
    val shape = RoundedCornerShape(50)
    Row(Modifier.height(32.dp).clip(shape).background(if (bad) k.tint(k.danger) else k.surface2)
        .border(1.dp, if (bad) k.danger.copy(alpha = 0.4f) else k.border, shape).padding(start = 3.dp, end = 2.dp),
        verticalAlignment = Alignment.CenterVertically) {
        if (bad) Spacer(Modifier.width(7.dp)) else { MailAvatar(a, 24.dp); Spacer(Modifier.width(7.dp)) }
        Text(if (bad) a.addr.ifBlank { a.name } else a.display, style = MaterialTheme.typography.labelLarge, color = if (bad) k.danger else k.text,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 200.dp))
        Icon(Icons.Outlined.Close, "Remove ${a.addr}", tint = k.text3,
            modifier = Modifier.padding(start = 2.dp).size(28.dp).clip(CircleShape).clickable(onClick = onRemove).padding(6.dp))
    }
}

/** The choices for a swipe in Settings: (stored value, label). */
internal val SWIPE_CHOICES = listOf("archive" to "Archive", "trash" to "Trash", "snooze" to "Snooze", "read" to "Read / unread", "star" to "Star", "none" to "Nothing")

/** What a swipe does for [choice] on [t] in [view], or null when swiping that way does nothing. */
@androidx.compose.runtime.Composable
internal fun swipeAction(choice: String, t: MailThread, view: String, run: (MailThread, String) -> Unit): SwipeAction? {
    val k = kern
    return when (choice) {
        "archive" -> {
            val toInbox = view == "archive" || view == "trash"
            SwipeAction(if (toInbox) "Inbox" else "Archive", if (toInbox) Icons.Outlined.Inbox else Icons.Outlined.Archive, k.green, leaves = true) { run(t, "archive") }
        }
        "trash" -> if (view == "trash") null else SwipeAction("Trash", Icons.Outlined.Delete, k.danger, leaves = true) { run(t, "trash") }
        "snooze" -> if (view == "drafts" || view == "sent") null else SwipeAction("Snooze", Icons.Outlined.Schedule, k.accent, leaves = false) { run(t, "snooze") }
        "read" -> SwipeAction(if (t.unread > 0) "Read" else "Unread", Icons.Outlined.MarkEmailUnread, k.accent, leaves = false) { run(t, if (t.unread > 0) "read" else "unread") }
        "star" -> SwipeAction(if (t.starred) "Unstar" else "Star", Icons.Outlined.StarBorder, k.yellow, leaves = false) { run(t, "star") }
        else -> null
    }
}
