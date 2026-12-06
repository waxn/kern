package app.kern.ui.screens

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.drawable.BitmapDrawable
import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.People
import androidx.compose.material.icons.outlined.PersonAdd
import androidx.compose.material.icons.outlined.StarBorder
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.kern.app
import app.kern.data.ApiError
import app.kern.data.MailAddr
import app.kern.data.MailContact
import app.kern.data.MailContactCounts
import app.kern.data.MailSuggestion
import app.kern.ui.Nav
import app.kern.ui.Workspace
import app.kern.ui.components.EmptyState
import app.kern.ui.components.ErrorState
import app.kern.ui.components.KButton
import app.kern.ui.components.KField
import app.kern.ui.components.KTopBar
import app.kern.ui.components.ListRow
import app.kern.ui.components.Loading
import app.kern.ui.components.LocalSnack
import app.kern.ui.components.Pill
import app.kern.ui.components.SectionLabel
import app.kern.ui.theme.kern
import coil.imageLoader
import coil.request.ImageRequest
import coil.request.SuccessResult
import coil.size.Scale
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream

// Contacts in the Android app (the web's ContactsPage.svelte). Where pictures may be looked up
// (Gravatar, company icons) is chosen in the web app's mail settings.

/** Which addresses have a picture, shared by every avatar. */
internal object ContactPictures {
    val versions = mutableStateMapOf<String, Int>()
    private var owner = ""
    private var loadedAt = 0L
    private val wanted = mutableSetOf<String>()

    /** An opened message from [addr] has no picture: ask the server to look now (once per address), then check back. */
    suspend fun want(ctx: Context, addr: String) {
        val key = addr.trim().lowercase()
        if (!key.contains('@') || versions.containsKey(key) || !wanted.add(key)) return
        try { ctx.app.kern.mailWantPhoto(key) } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (_: Exception) { return }
        for (wait in listOf(5_000L, 10_000L)) {
            kotlinx.coroutines.delay(wait)
            if (versions.containsKey(key)) return
            load(ctx, force = true)
        }
    }

    private fun ownerOf(ctx: Context) = ctx.app.api.base + "|" + (ctx.app.settings.user?.username ?: "")

    /** Reads the list again if it is older than a minute, or [force]d. Keeps what it has if the server can't say. */
    suspend fun load(ctx: Context, force: Boolean = false) {
        val who = ownerOf(ctx)
        if (who != owner) { versions.clear(); owner = who; loadedAt = 0 }
        val now = System.currentTimeMillis()
        if (!force && now - loadedAt < 60_000) return
        loadedAt = now
        val fresh = try {
            ctx.app.kern.mailAvatars()
        } catch (e: kotlinx.coroutines.CancellationException) {
            loadedAt = 0 // the screen left before the answer; the next avatar asks again
            throw e
        } catch (_: Exception) { return }
        if (ownerOf(ctx) != who) return
        versions.keys.retainAll(fresh.keys)
        versions.putAll(fresh)
    }

    /** With [brand] (the message passed DMARC for its domain) the company's logo, kept under "@domain", may stand in. */
    fun url(ctx: Context, addr: String, brand: Boolean = false): String? {
        if (owner != ownerOf(ctx)) return null
        var key = addr.trim().lowercase()
        var version = versions[key]
        if (version == null && brand) {
            key = "@" + key.substringAfterLast('@')
            version = versions[key]
        }
        if (version == null) return null
        // "u" keeps two accounts' pictures apart in the image cache.
        return "${ctx.app.api.base}/api/mail/avatar?a=${Uri.encode(key)}&v=$version&u=${Uri.encode(ctx.app.settings.user?.username ?: "")}"
    }
}

/** The address of [addr]'s picture, or null when there is none. */
@Composable
internal fun contactPictureUrl(addr: String, brand: Boolean = false, want: Boolean = false): String? {
    val ctx = LocalContext.current
    LaunchedEffect(addr, want) {
        ContactPictures.load(ctx)
        if (want) ContactPictures.want(ctx, addr)
    }
    return ContactPictures.url(ctx, addr, brand)
}

/** Splits a recipient line into what is already entered and the address being typed. */
internal fun lastRecipient(s: String): Pair<String, String> {
    var quoted = false
    var angle = false
    var cut = 0
    s.forEachIndexed { i, c ->
        when {
            c == '"' && !angle -> quoted = !quoted
            c == '<' && !quoted -> angle = true
            c == '>' && !quoted -> angle = false
            (c == ',' || c == ';') && !quoted && !angle -> cut = i + 1
        }
    }
    return s.substring(0, cut) to s.substring(cut).trim()
}

/** [s] with the address being typed replaced by [pick], ready for the next one. */
internal fun completeRecipient(s: String, pick: MailAddr): String {
    val before = lastRecipient(s).first.trim()
    return (if (before.isEmpty()) "" else "$before ") + addrsText(listOf(pick)) + ", "
}

/** A To, Cc or Bcc line that suggests contacts as you type. */
@Composable
internal fun RecipientField(ws: Workspace, value: String, onChange: (String) -> Unit, label: String, trailing: (@Composable () -> Unit)? = null) {
    val k = kern
    var field by remember { mutableStateOf(TextFieldValue(value, TextRange(value.length))) }
    // Text set from outside (a reply being filled in) puts the cursor at its end.
    if (field.text != value) field = TextFieldValue(value, TextRange(value.length))
    var focused by remember { mutableStateOf(false) }
    var found by remember { mutableStateOf<List<MailSuggestion>>(emptyList()) }
    val token = lastRecipient(value).second
    LaunchedEffect(token, focused) {
        if (!focused || token.isEmpty() || token.endsWith(">")) { found = emptyList(); return@LaunchedEffect }
        kotlinx.coroutines.delay(200)
        val entered = parseAddrs(lastRecipient(value).first).map { it.addr.lowercase() }.toSet()
        found = try {
            ws.kern.mailSuggest(token).filter { it.addr.lowercase() !in entered && !it.addr.equals(token, true) }.take(5)
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (_: Exception) { emptyList() }
    }
    Column(Modifier.fillMaxWidth().onFocusChanged { focused = it.hasFocus }) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = field, onValueChange = { field = it; onChange(it.text) }, label = { Text(label) }, singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
                shape = androidx.compose.foundation.shape.RoundedCornerShape(10.dp),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = k.accent, unfocusedBorderColor = k.borderStrong, focusedLabelColor = k.accent,
                    unfocusedLabelColor = k.text2, cursorColor = k.accent, focusedContainerColor = k.bg, unfocusedContainerColor = k.bg,
                ),
                modifier = Modifier.weight(1f),
            )
            trailing?.invoke()
        }
        found.forEach { s ->
            val who = MailAddr(s.name, s.addr)
            Row(Modifier.fillMaxWidth().clickable { onChange(completeRecipient(value, who)); found = emptyList() }.padding(horizontal = 4.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically) {
                MailAvatar(who, 30.dp)
                Spacer(Modifier.width(10.dp))
                Column(Modifier.weight(1f)) {
                    Text(who.display, style = MaterialTheme.typography.bodyMedium, color = k.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(s.addr, style = MaterialTheme.typography.bodySmall, color = k.text3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

private val VIEWS = listOf("contacts" to "Contacts", "frequent" to "Frequent", "other" to "Other contacts", "starred" to "Starred", "hidden" to "Removed")
// Like Google Contacts (backend/mail/contacts.py): Contacts are the people you chose.
private val EMPTY = mapOf(
    "contacts" to "Add the people you want at hand, or pick from the suggestions.",
    "frequent" to "The people you write to most show up here.",
    "other" to "Everyone you write to or hear from shows up here.",
    "starred" to "Star a contact to keep them at hand.",
    "hidden" to "Contacts you remove are listed here.",
)

private fun contactError(e: Exception): String =
    if (e is ApiError && e.status == 404) "Your Kern server doesn't have contacts yet. Update it, then try again." else e.message ?: "Something went wrong."

@Composable
fun MailContactsScreen(ws: Workspace, nav: Nav) {
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val ctx = LocalContext.current
    var view by rememberSaveable { mutableStateOf("contacts") }
    var query by rememberSaveable { mutableStateOf("") }
    var rows by remember { mutableStateOf<List<MailContact>?>(null) }
    var total by remember { mutableStateOf(0) }
    var counts by remember { mutableStateOf(MailContactCounts()) }
    var suggestions by remember { mutableStateOf<List<MailContact>>(emptyList()) }
    var error by remember { mutableStateOf<String?>(null) }
    var attempt by remember { mutableStateOf(0) }
    var more by remember { mutableStateOf(false) }
    var adding by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) { ContactPictures.load(ctx, force = true) }
    LaunchedEffect(view, query, attempt) {
        rows = null; error = null
        if (query.isNotEmpty()) kotlinx.coroutines.delay(250)
        try {
            val r = ws.kern.mailContacts(view, query.trim())
            rows = r.contacts; total = r.total; counts = r.counts; suggestions = r.suggestions
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) { error = contactError(e) }
    }

    fun loadMore() = scope.launch {
        val have = rows ?: return@launch
        val asked = view to query
        more = true
        try {
            val r = ws.kern.mailContacts(view, query.trim(), have.size)
            if (asked == view to query && rows === have) { rows = (have + r.contacts).distinctBy { it.id }; total = r.total }
        } catch (e: Exception) { snack.error(e) } finally { more = false }
    }

    Column(Modifier.fillMaxSize().background(kern.bg).statusBarsPadding().imePadding()) {
        KTopBar("Contacts", onBack = { nav.back() }) {
            IconButton(onClick = { adding = true }) { Icon(Icons.Outlined.PersonAdd, "Add contact", tint = kern.accent) }
        }
        KField(query, { query = it }, "Search contacts", modifier = Modifier.padding(horizontal = 16.dp))
        Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            VIEWS.forEach { (v, label) ->
                val n = when (v) { "contacts" -> counts.contacts; "other" -> counts.other; "starred" -> counts.starred; "hidden" -> counts.hidden; else -> 0 }
                Pill(label + if (n > 0) " $n" else "", if (v == view) kern.accent else kern.text2, onClick = { view = v })
            }
        }
        val list = rows
        val failed = error
        val offer = if (view == "contacts" && query.isBlank()) suggestions else emptyList()
        fun quick(c: MailContact, done: String?, vararg change: Pair<String, Any?>) = scope.launch {
            try {
                ws.kern.mailChangeContact(c.id, *change)
                if (done != null) snack.show(done)
                attempt++
            } catch (e: Exception) { snack.error(e) }
        }
        when {
            failed != null -> ErrorState(failed) { attempt++ }
            list == null -> Loading()
            list.isEmpty() && offer.isEmpty() -> if (query.isBlank()) EmptyState(Icons.Outlined.People, "No contacts here", EMPTY[view])
                else EmptyState(Icons.Outlined.People, "No one matches")
            else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(bottom = 32.dp)) {
                if (offer.isNotEmpty()) {
                    item(key = "suggest") { SectionLabel("Suggestions: people you write to often") }
                    items(offer, key = { "s" + it.id }) { c ->
                        ListRow(c.asAddr.display, subtitle = c.addr, leading = { MailAvatar(c.asAddr) },
                            trailing = {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    TextButton(onClick = { quick(c, "Added ${c.asAddr.display}", "saved" to true) }) { Text("Add", color = kern.accent) }
                                    IconButton(onClick = { quick(c, null, "dismissed" to true) }) { Icon(Icons.Outlined.Close, "Not now", tint = kern.text3) }
                                }
                            }) { nav.go("mail/contact/${c.id}") }
                    }
                    if (list.isNotEmpty()) item(key = "all") { SectionLabel("Contacts") }
                }
                items(list, key = { it.id }) { c ->
                    val sub = when {
                        view == "frequent" || view == "other" -> listOfNotNull(c.sent.takeIf { it > 0 }?.let { "$it sent" },
                            c.received.takeIf { it > 0 }?.let { "$it received" }).joinToString(" · ").ifBlank { c.addr }
                        c.role.isNotBlank() -> c.role
                        else -> c.addr
                    }
                    ListRow(c.asAddr.display, subtitle = sub, leading = { MailAvatar(c.asAddr) },
                        trailing = if (c.starred) {
                            { Icon(Icons.Filled.Star, "Starred", tint = kern.yellow) }
                        } else null) { nav.go("mail/contact/${c.id}") }
                }
                if (list.size < total) item {
                    KButton(if (more) "Loading…" else "Show more", Modifier.fillMaxWidth().padding(16.dp), enabled = !more) { loadMore() }
                }
            }
        }
    }

    if (adding) {
        var address by remember { mutableStateOf("") }
        var name by remember { mutableStateOf("") }
        var phone by remember { mutableStateOf("") }
        var company by remember { mutableStateOf("") }
        var busy by remember { mutableStateOf(false) }
        AlertDialog(
            onDismissRequest = { adding = false },
            containerColor = kern.surface,
            title = { Text("Add contact") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    KField(name, { name = it }, "Name")
                    KField(address, { address = it }, "Email address", keyboard = KeyboardOptions(keyboardType = KeyboardType.Email))
                    KField(phone, { phone = it.take(64) }, "Phone", keyboard = KeyboardOptions(keyboardType = KeyboardType.Phone))
                    KField(company, { company = it.take(200) }, "Company")
                }
            },
            confirmButton = {
                TextButton(enabled = !busy && address.isNotBlank(), onClick = {
                    scope.launch {
                        busy = true
                        try {
                            val made = ws.kern.mailAddContact(address.trim(), name.trim(), phone.trim(), company.trim())
                            adding = false
                            nav.go("mail/contact/${made.id}")
                        } catch (e: Exception) { snack.show(contactError(e)) } finally { busy = false }
                    }
                }) { Text("Add", color = kern.accent) }
            },
            dismissButton = { TextButton(onClick = { adding = false }) { Text("Cancel", color = kern.text2) } },
        )
    }
}

/** The chosen picture as a small square JPEG: the server takes at most 512 KB. */
private suspend fun squareJpeg(ctx: Context, uri: Uri): ByteArray? {
    // Coil reads it at a small size and turns photos the right way up.
    val request = ImageRequest.Builder(ctx).data(uri).size(320).scale(Scale.FILL).allowHardware(false).build()
    val drawable = (ctx.imageLoader.execute(request) as? SuccessResult)?.drawable ?: return null
    val source = (drawable as? BitmapDrawable)?.bitmap ?: return null
    return withContext(Dispatchers.Default) {
        val side = minOf(source.width, source.height)
        val size = minOf(side, 320)
        val out = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(out)
        canvas.drawColor(Color.WHITE) // JPEG has no transparency
        val left = (source.width - side) / 2
        val top = (source.height - side) / 2
        canvas.drawBitmap(source, android.graphics.Rect(left, top, left + side, top + side), android.graphics.Rect(0, 0, size, size),
            android.graphics.Paint(android.graphics.Paint.FILTER_BITMAP_FLAG))
        ByteArrayOutputStream().also { out.compress(Bitmap.CompressFormat.JPEG, 88, it) }.toByteArray()
    }
}

private fun history(c: MailContact, h24: Boolean): String = listOfNotNull(
    "You sent ${c.sent}",
    "received ${c.received}",
    c.lastSent?.let { "you last wrote ${mailDate(it, h24)}" },
    c.lastSeen?.let { "latest mail ${mailDate(it, h24)}" },
    when (c.photoSource) {
        "upload" -> "picture: your upload"; "email" -> "picture: from their email"; "gravatar" -> "picture: from Gravatar"
        "bimi" -> "picture: their company's logo"
        "site" -> "picture: their website's icon"; else -> null
    },
).joinToString(" · ")

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun MailContactScreen(ws: Workspace, nav: Nav, id: Long) {
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val ctx = LocalContext.current
    val h24 = android.text.format.DateFormat.is24HourFormat(ctx)
    var person by remember { mutableStateOf<MailContact?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var attempt by remember { mutableStateOf(0) }
    // What is being typed survives the picture chooser and turning the phone; null until first loaded.
    var name by rememberSaveable { mutableStateOf<String?>(null) }
    var notes by rememberSaveable { mutableStateOf<String?>(null) }
    var phone by rememberSaveable { mutableStateOf<String?>(null) }
    var company by rememberSaveable { mutableStateOf<String?>(null) }
    var jobTitle by rememberSaveable { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var removing by remember { mutableStateOf(false) }
    var leaving by remember { mutableStateOf(false) }

    /** Takes the server's answer without overwriting unsaved typing. */
    fun show(c: MailContact) {
        val old = person
        if (name == null || name == old?.customName) name = c.customName
        if (notes == null || notes == old?.notes) notes = c.notes
        if (phone == null || phone == old?.phone) phone = c.phone
        if (company == null || company == old?.company) company = c.company
        if (jobTitle == null || jobTitle == old?.jobTitle) jobTitle = c.jobTitle
        person = c
    }

    LaunchedEffect(id, attempt) {
        error = null
        try { show(ws.kern.mailContact(id)) } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) { error = contactError(e) }
    }

    fun run(done: String? = null, call: suspend () -> MailContact) = scope.launch {
        busy = true
        try {
            show(call())
            if (done != null) snack.show(done)
        } catch (e: Exception) { snack.error(e) } finally { busy = false }
    }

    val pick = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) scope.launch {
            busy = true
            try {
                val jpeg = squareJpeg(ctx, uri)
                if (jpeg == null) snack.show("That picture couldn't be read.") else {
                    show(ws.kern.mailSetContactPhoto(id, jpeg))
                    ContactPictures.load(ctx, force = true)
                }
            } catch (e: Exception) { snack.error(e) } finally { busy = false }
        }
    }

    val c = person
    val dirty = c != null && (name != c.customName || notes != c.notes || phone != c.phone || company != c.company || jobTitle != c.jobTitle)
    fun save() = run("Saved") {
        // The server tidies what you typed; take its version.
        val saved = ws.kern.mailChangeContact(id, "name" to name.orEmpty(), "notes" to notes.orEmpty(),
            "phone" to phone.orEmpty(), "company" to company.orEmpty(), "jobTitle" to jobTitle.orEmpty())
        name = saved.customName; notes = saved.notes; phone = saved.phone; company = saved.company; jobTitle = saved.jobTitle
        saved
    }
    BackHandler(enabled = dirty) { leaving = true }

    Column(Modifier.fillMaxSize().background(kern.bg).statusBarsPadding().imePadding()) {
        KTopBar("Contact", onBack = { if (dirty) leaving = true else nav.back() }) {
            if (c != null) IconButton(onClick = { run { ws.kern.mailChangeContact(id, "starred" to !c.starred) } }, enabled = !busy) {
                Icon(if (c.starred) Icons.Filled.Star else Icons.Outlined.StarBorder, if (c.starred) "Unstar" else "Star", tint = if (c.starred) kern.yellow else kern.text2)
            }
        }
        val failed = error
        when {
            c == null && failed != null -> ErrorState(failed) { attempt++ }
            c == null -> Loading()
            else -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    MailAvatar(c.asAddr, 88.dp)
                    Spacer(Modifier.height(10.dp))
                    Text(c.asAddr.display, style = MaterialTheme.typography.titleLarge, color = kern.text)
                    if (c.role.isNotBlank()) Text(c.role, style = MaterialTheme.typography.bodyMedium, color = kern.text2)
                    Text(c.addr, style = MaterialTheme.typography.bodyMedium, color = kern.text2)
                    if (c.customName.isNotBlank() && c.mailName.isNotBlank() && c.mailName != c.customName)
                        Text("Signs as ${c.mailName}", style = MaterialTheme.typography.bodySmall, color = kern.text3)
                    Spacer(Modifier.height(6.dp))
                    Text(history(c, h24), style = MaterialTheme.typography.bodySmall, color = kern.text3)
                }
                FlowRow(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 14.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    KButton("Write", primary = true) { nav.go("mail/compose?to=" + Uri.encode(addrsText(listOf(c.asAddr)))) }
                    if (c.phone.isNotBlank()) KButton("Call") {
                        ctx.startActivity(android.content.Intent(android.content.Intent.ACTION_DIAL, Uri.parse("tel:" + c.phone.filter { it.isDigit() || it == '+' })))
                    }
                    KButton(if (c.photoSource == "upload") "Change picture" else "Upload picture", enabled = !busy) {
                        pick.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                    }
                    if (c.photoSource == "upload") KButton("Remove picture", enabled = !busy) {
                        run { ws.kern.mailRemoveContactPhoto(id).also { ContactPictures.load(ctx, force = true) } }
                    }
                    if (c.hidden) KButton("Restore", enabled = !busy) { run("Restored") { ws.kern.mailChangeContact(id, "hidden" to false) } }
                    else {
                        if (!c.saved && !c.starred) KButton("Add to contacts", enabled = !busy) { run("Added to contacts") { ws.kern.mailChangeContact(id, "saved" to true) } }
                        KButton("Remove", enabled = !busy) { removing = true }
                    }
                }
                Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    KField(name.orEmpty(), { name = it.take(200) }, "Name", placeholder = c.mailName.ifBlank { null })
                    KField(phone.orEmpty(), { phone = it.take(64) }, "Phone", keyboard = KeyboardOptions(keyboardType = KeyboardType.Phone))
                    KField(company.orEmpty(), { company = it.take(200) }, "Company")
                    KField(jobTitle.orEmpty(), { jobTitle = it.take(200) }, "Job title")
                    KField(notes.orEmpty(), { notes = it.take(10_000) }, "Notes", singleLine = false, minLines = 4)
                    KButton("Save", primary = true, enabled = dirty && !busy) { save() }
                }
                SectionLabel("Recent conversations")
                if (c.threads.isEmpty()) Text("None yet.", style = MaterialTheme.typography.bodyMedium, color = kern.text3, modifier = Modifier.padding(horizontal = 20.dp))
                c.threads.forEach { t ->
                    ListRow(t.subject.ifBlank { "(no subject)" }, subtitle = t.snippet,
                        trailing = { Text(mailDate(t.lastDate, h24), style = MaterialTheme.typography.bodySmall, color = kern.text3) }) { nav.go("mail/thread/${t.id}") }
                }
                Spacer(Modifier.height(32.dp).navigationBarsPadding())
            }
        }
    }

    if (removing) AlertDialog(
        onDismissRequest = { removing = false },
        containerColor = kern.surface,
        title = { Text("Remove this contact?") },
        text = { Text("Their name, notes and star are cleared and they stop being suggested. Your mail stays.", color = kern.text2) },
        confirmButton = {
            TextButton(onClick = {
                removing = false
                scope.launch {
                    busy = true
                    try {
                        ws.kern.mailRemoveContact(id)
                        ContactPictures.load(ctx, force = true)
                        nav.back()
                        snack.show("Removed. Restore them from the Removed list.")
                    } catch (e: Exception) { snack.error(e) } finally { busy = false }
                }
            }) { Text("Remove", color = kern.danger) }
        },
        dismissButton = { TextButton(onClick = { removing = false }) { Text("Cancel", color = kern.text2) } },
    )
    if (leaving) AlertDialog(
        onDismissRequest = { leaving = false },
        containerColor = kern.surface,
        title = { Text("Discard your changes?") },
        confirmButton = { TextButton(onClick = { leaving = false; nav.back() }) { Text("Discard", color = kern.danger) } },
        dismissButton = { TextButton(onClick = { leaving = false }) { Text("Keep editing", color = kern.accent) } },
    )
}
