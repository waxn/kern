package app.kern.data

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.serialization.encodeToString

/** Local, per-device preferences (the server keeps everything else). */
class Settings(context: Context) {
    private val p = context.getSharedPreferences("kern", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = p.getString("server", "") ?: ""
        set(v) {
            val url = v.trim().trimEnd('/')
            if (url != serverUrl) p.edit().remove("addresses").apply() // another server: its own addresses
            p.edit().putString("server", url).apply()
        }

    /**
     * Where each part of Kern answers ("home", "notes", "mail"), as the server's /api/site said; empty
     * when it all runs on the one address (see Api.address).
     */
    var addresses: Map<String, String>
        get() = runCatching { KernJson.decodeFromString<Map<String, String>>(p.getString("addresses", null) ?: "{}") }.getOrDefault(emptyMap())
        set(v) {
            val ok = listOf("home", "notes", "mail").all { k -> v[k].orEmpty().let { it.startsWith("https://") || it.startsWith("http://") } }
            val keep = if (ok) v.filterKeys { it in setOf("home", "notes", "mail") }.mapValues { it.value.trimEnd('/') } else emptyMap()
            if (keep != addresses) p.edit().putString("addresses", KernJson.encodeToString(keep)).apply()
        }

    private val _theme = MutableStateFlow(p.getString("theme", "system") ?: "system")
    val theme: StateFlow<String> = _theme
    fun setTheme(v: String) { p.edit().putString("theme", v).apply(); _theme.value = v }

    private val _editorSize = MutableStateFlow(p.getString("editor_size", "normal") ?: "normal")
    val editorSize: StateFlow<String> = _editorSize
    fun setEditorSize(v: String) { p.edit().putString("editor_size", v).apply(); _editorSize.value = v }

    var notifyTasks: Boolean
        get() = p.getBoolean("notify_tasks", true)
        set(v) = p.edit().putBoolean("notify_tasks", v).apply()
    var notifyCards: Boolean
        get() = p.getBoolean("notify_cards", true)
        set(v) = p.edit().putBoolean("notify_cards", v).apply()
    /** Hour of the day (local) after which the daily reminders are sent. */
    var notifyHour: Int
        get() = p.getInt("notify_hour", 8)
        set(v) = p.edit().putInt("notify_hour", v.coerceIn(0, 23)).apply()

    /** The Android 13+ notification permission was asked for once already (asked once per install, not on every start). */
    var notifyAsked: Boolean
        get() = p.getBoolean("notify_asked", false)
        set(v) = p.edit().putBoolean("notify_asked", v).apply()

    /** Minutes between flashcard reminders while cards are due; 0 = once a day. */
    var cardsEveryMin: Int
        get() = p.getInt("cards_every", 90)
        set(v) = p.edit().putInt("cards_every", v).apply()
    /** Hour of the day (local) after which no more reminders are sent. */
    var quietHour: Int
        get() = p.getInt("quiet_hour", 22)
        set(v) = p.edit().putInt("quiet_hour", v.coerceIn(1, 24)).apply()
    /** Last flashcard reminder or review, so reminders keep their cooldown. */
    var cardsLastNudge: Long
        get() = p.getLong("cards_last_nudge", 0)
        set(v) = p.edit().putLong("cards_last_nudge", v).apply()

    /** Only remind once at least this many cards are waiting. */
    var cardsMin: Int
        get() = p.getInt("cards_min", 1)
        set(v) = p.edit().putInt("cards_min", v.coerceAtLeast(1)).apply()
    /** Count new cards as "waiting", not just reviews that are due. */
    var cardsIncludeNew: Boolean
        get() = p.getBoolean("cards_include_new", true)
        set(v) = p.edit().putBoolean("cards_include_new", v).apply()
    /** "Later" on a card reminder holds the next one off for this many minutes. */
    var cardsSnoozeMin: Int
        get() = p.getInt("cards_snooze", 60)
        set(v) = p.edit().putInt("cards_snooze", v).apply()
    /** Remind about overdue tasks too, not only those due today. */
    var tasksIncludeOverdue: Boolean
        get() = p.getBoolean("tasks_overdue", true)
        set(v) = p.edit().putBoolean("tasks_overdue", v).apply()
    /** Only tasks at or above this priority (0 = all). */
    var tasksMinPriority: Int
        get() = p.getInt("tasks_min_priority", 0)
        set(v) = p.edit().putInt("tasks_min_priority", v.coerceIn(0, 3)).apply()
    /** Days of the week reminders are sent on, 1 = Monday … 7 = Sunday. */
    var reminderDays: Set<Int>
        get() = (p.getString("reminder_days", "1234567") ?: "1234567").mapNotNull { it.digitToIntOrNull() }.toSet()
        set(v) = p.edit().putString("reminder_days", v.sorted().joinToString("")).apply()

    var user: User?
        get() = p.getString("user", null)?.let { runCatching { KernJson.decodeFromString<User>(it) }.getOrNull() }
        set(v) = p.edit().putString("user", v?.let { KernJson.encodeToString(it) }).apply()

    // Last-sent markers so each reminder is sent once per day.
    fun sentToday(key: String, day: String) = p.getString("sent_$key", "") == day
    fun markSent(key: String, day: String) = p.edit().putString("sent_$key", day).apply()

    // Cached data for widgets and offline glances.
    var cachedTasks: List<Task>
        get() = p.getString("cache_tasks", null)?.let { runCatching { KernJson.decodeFromString<List<Task>>(it) }.getOrNull() } ?: emptyList()
        set(v) = p.edit().putString("cache_tasks", KernJson.encodeToString(v)).apply()
    var cachedDue: Int
        get() = p.getInt("cache_due", 0)
        set(v) = p.edit().putInt("cache_due", v).apply()
    var cachedNew: Int
        get() = p.getInt("cache_new", 0)
        set(v) = p.edit().putInt("cache_new", v).apply()
    var cachedDocs: List<Doc>
        get() = p.getString("cache_docs", null)?.let { runCatching { KernJson.decodeFromString<List<Doc>>(it) }.getOrNull() } ?: emptyList()
        set(v) = p.edit().putString("cache_docs", KernJson.encodeToString(v)).apply()
    var cachedAt: Long
        get() = p.getLong("cache_at", 0)
        set(v) = p.edit().putLong("cache_at", v).apply()

    /** Unread Inbox conversations at the last check (null before the first), for "New mail". */
    var mailUnread: Int?
        get() = if (p.contains("mail_unread")) p.getInt("mail_unread", 0) else null
        set(v) = p.edit().apply { if (v == null) remove("mail_unread") else putInt("mail_unread", v) }.apply()

    /**
     * Unseen-change counts per watched bookmark at the last check ("id:n" lines), so only new
     * changes notify. Null until the first check, which only records what is already there.
     */
    var webUnseen: Map<Long, Int>?
        get() = p.getString("web_unseen", null)?.split("\n")?.mapNotNull { line ->
            val (id, n) = line.split(":").takeIf { it.size == 2 } ?: return@mapNotNull null
            (id.toLongOrNull() ?: return@mapNotNull null) to (n.toIntOrNull() ?: 0)
        }?.toMap()
        set(v) = p.edit().putString("web_unseen", v?.entries?.joinToString("\n") { "${it.key}:${it.value}" }).apply()

    // ---- Kern Mail ------------------------------------------------------------
    /** Instant notifications: keep a connection to the server open (MailPushService). */
    var mailPush: Boolean
        get() = p.getBoolean("mail_push", true)
        set(v) = p.edit().putBoolean("mail_push", v).apply()

    /** Sender and subject in new-mail notifications (the lock screen always shows only "New mail"). */
    var mailShowDetails: Boolean
        get() = p.getBoolean("mail_details", true)
        set(v) = p.edit().putBoolean("mail_details", v).apply()

    /** Notify only for Primary mail: promotions, social, updates and forums stay quiet. */
    var mailPrimaryOnly: Boolean
        get() = p.getBoolean("mail_primary_only", true)
        set(v) = p.edit().putBoolean("mail_primary_only", v).apply()

    /** Dark email bodies in the dark theme (each message can switch back to its colors). */
    var mailDarkEmails: Boolean
        get() = p.getBoolean("mail_dark", true)
        set(v) = p.edit().putBoolean("mail_dark", v).apply()

    /** What swiping a conversation does: archive, trash, snooze, read, star or none. */
    private val _swipeRight = MutableStateFlow(p.getString("mail_swipe_right", "archive") ?: "archive")
    val swipeRight: StateFlow<String> = _swipeRight
    fun setSwipeRight(v: String) { p.edit().putString("mail_swipe_right", v).apply(); _swipeRight.value = v }
    private val _swipeLeft = MutableStateFlow(p.getString("mail_swipe_left", "snooze") ?: "snooze")
    val swipeLeft: StateFlow<String> = _swipeLeft
    fun setSwipeLeft(v: String) { p.edit().putString("mail_swipe_left", v).apply(); _swipeLeft.value = v }

    /** Last change-feed id the push service handled. */
    var mailSince: Long?
        get() = if (p.contains("mail_since")) p.getLong("mail_since", 0) else null
        set(v) = p.edit().apply { if (v == null) remove("mail_since") else putLong("mail_since", v) }.apply()

    /** How long the server may hold a push request (grows while the network path allows it). */
    var mailWait: Int
        get() = p.getInt("mail_wait", 50)
        set(v) = p.edit().putInt("mail_wait", v).apply()

    /** Conversations with a notification showing (so reading them elsewhere clears it). */
    var mailNotified: Set<Long>
        get() = p.getStringSet("mail_notified", emptySet())!!.mapNotNull { it.toLongOrNull() }.toSet()
        set(v) = p.edit().putStringSet("mail_notified", v.map { it.toString() }.toSet()).apply()

    /** The Inbox's first page as last seen, shown at once on the next start. */
    var mailInboxCache: String?
        get() = p.getString("mail_inbox", null)
        set(v) = p.edit().putString("mail_inbox", v).apply()

    /** The Inbox tab last shown: "all", "primary", "promotions", "social", "updates" or "forums". */
    var mailTab: String
        get() = p.getString("mail_tab", "all") ?: "all"
        set(v) = p.edit().putString("mail_tab", v).apply()

    var recentSearches: List<String>
        get() = p.getString("recent_searches", "")!!.split("\n").filter { it.isNotBlank() }
        set(v) = p.edit().putString("recent_searches", v.take(8).joinToString("\n")).apply()

    fun clearAccount() {
        p.edit().remove("user").remove("cache_tasks").remove("cache_due").remove("cache_new")
            .remove("cache_docs").remove("cache_at").remove("recent_searches").remove("web_unseen")
            .remove("mail_unread").remove("mail_since").remove("mail_notified").remove("mail_inbox").remove("mail_wait").apply()
    }
}
