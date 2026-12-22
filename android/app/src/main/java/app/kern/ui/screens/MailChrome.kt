package app.kern.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.Send
import androidx.compose.material.icons.automirrored.outlined.OpenInNew
import androidx.compose.material.icons.outlined.AllInbox
import androidx.compose.material.icons.outlined.Archive
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.ContactPage
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.FilterAlt
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material.icons.outlined.LocalShipping
import androidx.compose.material.icons.outlined.Menu
import androidx.compose.material.icons.outlined.Report
import androidx.compose.material.icons.outlined.Schedule
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.StarBorder
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.kern.data.MailAddr
import app.kern.data.MailFolder
import app.kern.data.MailTab
import app.kern.data.MailThread
import app.kern.ui.components.sparkleIcon
import app.kern.ui.components.tintOr
import app.kern.ui.theme.KernColors
import app.kern.ui.theme.kern

// The mail list's chrome on the phone: a menu button, a round search field and your picture on
// top; the folder's name and unread count under it (tap it for every folder); conversations as
// rounded cards grouped by day; folders, packages and contacts in a side drawer.

/** A conversation card's colour: a step up from the page in both themes. */
internal fun cardColor(k: KernColors): Color = if (k.dark) k.surface else k.surface2

/** Cards of one day sit together: round on the outside of the group, tight where they meet. */
internal fun cardShape(first: Boolean, last: Boolean): RoundedCornerShape {
    val outer = 20.dp
    val inner = 6.dp
    return RoundedCornerShape(
        topStart = if (first) outer else inner, topEnd = if (first) outer else inner,
        bottomStart = if (last) outer else inner, bottomEnd = if (last) outer else inner,
    )
}

/** Whose picture a conversation shows: the other person in it (the first recipient for mail you sent). */
internal fun threadFace(t: MailThread, me: String): MailAddr {
    val others = t.participants.filter { !it.addr.equals(me, ignoreCase = true) }
    return others.firstOrNull { !it.to } ?: others.firstOrNull() ?: t.participants.firstOrNull()
        ?: MailAddr(name = t.who)
}

/** Your picture with a thin accent ring, as in the top bar and the drawer. */
@Composable
internal fun RingAvatar(p: MailAddr, size: Dp, modifier: Modifier = Modifier) {
    val k = kern
    Box(modifier.size(size).border(2.dp, k.accent, CircleShape).padding(4.dp), contentAlignment = Alignment.Center) {
        MailAvatar(p, size = size - 8.dp)
    }
}

/**
 * The top of the list: menu (or Back), a round "Search mail" field that turns into the search box
 * when tapped, and your picture.
 */
@Composable
internal fun MailSearchBar(
    searching: Boolean,
    query: String,
    onQuery: (String) -> Unit,
    onOpenSearch: () -> Unit,
    onSearch: () -> Unit,
    onCloseSearch: () -> Unit,
    onMenu: (() -> Unit)?,
    onBack: (() -> Unit)?,
    me: MailAddr,
    onAvatar: () -> Unit,
) {
    val k = kern
    Row(Modifier.fillMaxWidth().height(64.dp).padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        when {
            searching -> IconButton(onClick = onCloseSearch) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Close search", tint = k.text2) }
            onMenu != null -> IconButton(onClick = onMenu) { Icon(Icons.Outlined.Menu, "Folders", tint = k.text2) }
            onBack != null -> IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back", tint = k.text2) }
        }
        Box(
            Modifier.weight(1f).height(48.dp).clip(CircleShape).background(k.surface2)
                .then(if (searching) Modifier else Modifier.clickable(onClickLabel = "Search mail", onClick = onOpenSearch))
                .padding(horizontal = 18.dp),
            contentAlignment = Alignment.Center,
        ) {
            if (searching) {
                val focus = remember { FocusRequester() }
                val keyboard = androidx.compose.ui.platform.LocalSoftwareKeyboardController.current
                // The keyboard comes up for a new search, not when coming back to results.
                LaunchedEffect(Unit) { if (query.isEmpty()) runCatching { focus.requestFocus() } }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                        if (query.isEmpty()) Text("Search mail", color = k.text3, fontSize = 15.sp, maxLines = 1)
                        BasicTextField(
                            query, onQuery, singleLine = true,
                            textStyle = TextStyle(color = k.text, fontSize = 15.sp, fontFamily = app.kern.ui.theme.Inter),
                            cursorBrush = SolidColor(k.accent),
                            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                            // Searching puts the keyboard away so the results have the screen.
                            keyboardActions = KeyboardActions(onSearch = { keyboard?.hide(); onSearch() }),
                            modifier = Modifier.fillMaxWidth().focusRequester(focus),
                        )
                    }
                    if (query.isNotEmpty()) Box(Modifier.size(32.dp).clip(CircleShape).clickable { onQuery("") }, contentAlignment = Alignment.Center) {
                        Icon(Icons.Outlined.Close, "Clear", tint = k.text3, modifier = Modifier.size(18.dp))
                    }
                }
            } else {
                Text("Search mail", color = k.text2, fontSize = 15.sp, maxLines = 1, textAlign = TextAlign.Center)
            }
        }
        if (!searching) {
            Spacer(Modifier.width(8.dp))
            RingAvatar(me, 44.dp, Modifier.clip(CircleShape).clickable(onClickLabel = "Settings", onClick = onAvatar))
            Spacer(Modifier.width(4.dp))
        } else Spacer(Modifier.width(10.dp))
    }
}

/**
 * The folder line under the search field: "Inbox 12 ⌄" (tap for every folder), then Unread only,
 * Ask Intelligence and the rest.
 */
@Composable
internal fun MailFolderBar(
    title: String,
    count: Int,
    onFolders: () -> Unit,
    filterable: Boolean,
    unreadOnly: Boolean,
    onUnreadOnly: (Boolean) -> Unit,
    onAsk: () -> Unit,
    more: @Composable () -> Unit,
) {
    val k = kern
    Row(Modifier.fillMaxWidth().height(48.dp).padding(start = 10.dp, end = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        Row(
            Modifier.clip(RoundedCornerShape(10.dp)).clickable(onClickLabel = "Folders", onClick = onFolders).padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(title, fontSize = 16.sp, fontWeight = FontWeight.Medium, color = k.text, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = false))
            if (count > 0) Text(if (count > 999) "999+" else "%,d".format(count), fontSize = 16.sp, fontWeight = FontWeight.SemiBold,
                color = k.accent, modifier = Modifier.padding(start = 6.dp), maxLines = 1)
            Icon(Icons.Outlined.ExpandMore, null, tint = k.text2, modifier = Modifier.padding(start = 2.dp).size(20.dp))
        }
        Spacer(Modifier.weight(1f))
        if (filterable) Box {
            IconButton(onClick = { onUnreadOnly(!unreadOnly) }) {
                Icon(Icons.Outlined.FilterAlt, if (unreadOnly) "Showing unread only. Show all" else "Show unread only",
                    tint = if (unreadOnly) k.accent else k.text2)
            }
            if (unreadOnly) Box(Modifier.align(Alignment.TopEnd).padding(top = 12.dp, end = 12.dp).size(7.dp).clip(CircleShape).background(k.accent))
        }
        IconButton(onClick = onAsk) { Icon(sparkleIcon, "Ask Intelligence about your mail", tint = sparkleIcon.tintOr(k.accent)) }
        more()
    }
}

private val INBOX_CATEGORIES = listOf("all" to "All", "primary" to "Primary", "promotions" to "Promotions",
    "social" to "Social", "updates" to "Updates", "forums" to "Forums")

/** The Inbox's tabs (Primary, Promotions, Social, Updates, Forums, plus All) as small round chips with their unread counts. */
@Composable
internal fun InboxCategoryChips(selected: String, counts: Map<String, MailTab>, onPick: (String) -> Unit) {
    val k = kern
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        INBOX_CATEGORIES.forEach { (key, label) ->
            MailChip(label, key == selected, if (key == "all") 0 else counts[key]?.unread ?: 0) { onPick(key) }
        }
    }
}

/** A round choice chip, big enough for a thumb: the Inbox's tabs, Contacts' lists, Settings' choices.
 *  [idle] is the unpicked chip's fill (on a card, a shade that differs from the card). */
@Composable
internal fun MailChip(label: String, on: Boolean, count: Int = 0, idle: Color = kern.surface2, onClick: () -> Unit) {
    val k = kern
    Row(
        Modifier.heightIn(min = 34.dp).clip(CircleShape)
            .background(if (on) k.tint(k.accent) else idle)
            .clickable(onClick = onClick).padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(label, fontSize = 13.5.sp, fontWeight = if (on) FontWeight.SemiBold else FontWeight.Medium,
            color = if (on) k.accent else k.text2, maxLines = 1)
        if (count > 0) Text(if (count > 99) "99+" else "$count", fontSize = 12.sp, fontWeight = FontWeight.SemiBold,
            color = if (on) k.accent else k.text, modifier = Modifier.padding(start = 6.dp))
    }
}

/** The chip fill that stands out on a [cardColor] card in either theme. */
@Composable
internal fun chipOnCard(): Color = if (kern.dark) kern.surface2 else kern.bg

/** A round search field like the Inbox's, for lists inside Mail (Contacts). */
@Composable
internal fun MailSearchField(query: String, onQuery: (String) -> Unit, placeholder: String, modifier: Modifier = Modifier) {
    val k = kern
    val keyboard = androidx.compose.ui.platform.LocalSoftwareKeyboardController.current
    Row(
        modifier.fillMaxWidth().height(48.dp).clip(CircleShape).background(k.surface2).padding(start = 16.dp, end = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Outlined.Search, null, tint = k.text3, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(10.dp))
        Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
            if (query.isEmpty()) Text(placeholder, color = k.text3, fontSize = 15.sp, maxLines = 1)
            BasicTextField(
                query, onQuery, singleLine = true,
                textStyle = TextStyle(color = k.text, fontSize = 15.sp, fontFamily = app.kern.ui.theme.Inter),
                cursorBrush = SolidColor(k.accent),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { keyboard?.hide() }),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        if (query.isNotEmpty()) Box(Modifier.size(36.dp).clip(CircleShape).clickable { onQuery("") }, contentAlignment = Alignment.Center) {
            Icon(Icons.Outlined.Close, "Clear", tint = k.text3, modifier = Modifier.size(18.dp))
        }
    }
}

private fun roleIcon(role: String): ImageVector = when (role) {
    "inbox" -> Icons.Outlined.Inbox
    "starred" -> Icons.Outlined.StarBorder
    "snoozed" -> Icons.Outlined.Schedule
    "drafts" -> Icons.Outlined.Description
    "sent" -> Icons.AutoMirrored.Outlined.Send
    "archive" -> Icons.Outlined.Archive
    "all" -> Icons.Outlined.AllInbox
    "junk" -> Icons.Outlined.Report
    "trash" -> Icons.Outlined.Delete
    else -> Icons.Outlined.Folder
}

/** Folders of your own take the palette's colours in turn, so neighbours never match. */
private fun folderColor(k: KernColors, index: Int): Color = when (index % 7) {
    0 -> k.blue; 1 -> k.orange; 2 -> k.green; 3 -> k.purple; 4 -> k.pink; 5 -> k.yellow; else -> k.red
}

/** One place the drawer goes. */
internal class DrawerPlace(val key: String, val label: String, val role: String, val count: Int = 0)

/**
 * The side drawer: who you are, the mail folders (Inbox first, the web's order), your own folders,
 * and Packages, Contacts, Intelligence and Settings.
 */
@Composable
internal fun MailDrawer(
    me: MailAddr,
    folders: List<MailFolder>,
    view: String,
    parcels: Int,
    onPick: (String) -> Unit,
    onPackages: () -> Unit,
    onContacts: () -> Unit,
    onAsk: () -> Unit,
    onSettings: (() -> Unit)?,
    onOpenKern: (() -> Unit)?,
    open: Boolean = true,
) {
    val k = kern
    // Each time it opens it starts at the top, with you and the Inbox in view.
    val scroll = rememberScrollState()
    LaunchedEffect(open) { if (!open) scroll.scrollTo(0) }
    ModalDrawerSheet(
        drawerContainerColor = k.bg, drawerContentColor = k.text,
        drawerShape = RoundedCornerShape(topEnd = 24.dp, bottomEnd = 24.dp),
        modifier = Modifier.width(304.dp),
    ) {
        Column(Modifier.verticalScroll(scroll).padding(bottom = 24.dp)) {
            Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 16.dp, top = 20.dp, bottom = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                RingAvatar(me, 52.dp)
                Spacer(Modifier.width(14.dp))
                Column(Modifier.weight(1f)) {
                    Text(me.name.ifBlank { me.display }, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = k.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (me.addr.isNotBlank()) Text(me.addr, fontSize = 13.sp, color = k.text3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            val places = buildList {
                listOf("inbox", "starred", "snoozed", "drafts", "sent", "archive", "all", "junk", "trash").forEach { r ->
                    when (r) {
                        "starred" -> add(DrawerPlace("starred", "Starred", "starred"))
                        "all" -> add(DrawerPlace("all", "All mail", "all"))
                        else -> folders.firstOrNull { it.role == r }?.let { f ->
                            add(DrawerPlace(r, f.displayName.ifBlank { r.replaceFirstChar { it.uppercase() } }, r, if (r == "inbox" || r == "junk") f.unread else 0))
                        }
                    }
                }
            }
            places.forEach { p ->
                DrawerItem(roleIcon(p.role), p.label, selected = p.key == view, count = p.count) { onPick(p.key) }
            }
            val own = folders.filter { it.role.isBlank() }
            if (own.isNotEmpty()) {
                DrawerHeading("Folders")
                own.forEachIndexed { i, f ->
                    DrawerItem(Icons.Outlined.Folder, f.displayName.ifBlank { f.name }, selected = "f${f.id}" == view, count = f.unread,
                        tint = folderColor(k, i)) { onPick("f${f.id}") }
                }
            }
            DrawerHeading("More")
            DrawerItem(Icons.Outlined.LocalShipping, "Packages", selected = false, count = parcels, onClick = onPackages)
            DrawerItem(Icons.Outlined.ContactPage, "Contacts", selected = false, onClick = onContacts)
            DrawerItem(sparkleIcon, "Ask Intelligence", selected = false, tint = sparkleIcon.tintOr(k.text2), onClick = onAsk)
            if (onSettings != null) DrawerItem(Icons.Outlined.Settings, "Settings", selected = false, onClick = onSettings)
            if (onOpenKern != null) DrawerItem(Icons.AutoMirrored.Outlined.OpenInNew, "Open Kern", selected = false, onClick = onOpenKern)
        }
    }
}

@Composable
private fun DrawerHeading(text: String) {
    Text(text.uppercase(), fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.8.sp, color = kern.text3,
        modifier = Modifier.padding(start = 28.dp, end = 20.dp, top = 20.dp, bottom = 6.dp))
}

@Composable
private fun DrawerItem(icon: ImageVector, label: String, selected: Boolean, count: Int = 0, tint: Color? = null, onClick: () -> Unit) {
    val k = kern
    Row(
        Modifier.padding(horizontal = 12.dp).fillMaxWidth().height(50.dp).clip(CircleShape)
            .background(if (selected) k.tint(k.accent) else Color.Transparent)
            .clickable(onClick = onClick).padding(start = 16.dp, end = 18.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, tint = if (selected) k.accent else tint ?: k.text2, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(18.dp))
        Text(label, fontSize = 15.sp, fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
            color = if (selected) k.accent else k.text, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (count > 0) Text(if (count > 999) "999+" else "%,d".format(count), fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
            color = if (selected) k.accent else k.text2)
    }
}

/** A small outlined action under a message (Forward, Original colors, Why it's here): quieter than [MailPillButton]. */
@Composable
internal fun MailActionChip(text: String, icon: ImageVector, onClick: () -> Unit) {
    val k = kern
    Row(
        Modifier.height(34.dp).clip(CircleShape).border(1.dp, k.border, CircleShape)
            .clickable(onClick = onClick).padding(start = 11.dp, end = 13.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, tint = k.text2, modifier = Modifier.size(16.dp))
        Spacer(Modifier.width(6.dp))
        Text(text, color = k.text, fontSize = 13.sp, fontWeight = FontWeight.Medium, maxLines = 1)
    }
}

/** A round-ended button for the bottom of a conversation and the compose bar: accent when [primary], a soft fill otherwise. */
@Composable
internal fun MailPillButton(text: String, icon: ImageVector?, modifier: Modifier = Modifier, primary: Boolean = false, onClick: () -> Unit) {
    val k = kern
    Row(
        modifier.height(48.dp).clip(CircleShape).background(if (primary) k.accent else k.surface2)
            .clickable(onClick = onClick).padding(horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.Center,
    ) {
        val fg = if (primary) k.onAccent else k.text
        if (icon != null) { Icon(icon, null, tint = fg, modifier = Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)) }
        Text(text, color = fg, fontSize = 14.5.sp, fontWeight = if (primary) FontWeight.SemiBold else FontWeight.Medium, maxLines = 1)
    }
}
