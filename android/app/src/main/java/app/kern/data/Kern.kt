package app.kern.data

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.put
import java.net.URLEncoder
import java.time.LocalDate
import java.util.TimeZone

private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")

fun qs(vararg pairs: Pair<String, Any?>): String {
    val parts = pairs.filter { it.second != null && it.second.toString().isNotEmpty() }.map { "${it.first}=${enc(it.second.toString())}" }
    return if (parts.isEmpty()) "" else "?" + parts.joinToString("&")
}

/** Minutes behind UTC, the same sign as JavaScript's getTimezoneOffset(). */
fun tzo(): Int = -TimeZone.getDefault().getOffset(System.currentTimeMillis()) / 60000

fun today(): String = LocalDate.now().toString()

fun jsonOf(vararg pairs: Pair<String, Any?>): JsonObject = buildJsonObject {
    for ((k, v) in pairs) put(k, toJson(v))
}

fun toJson(v: Any?): JsonElement = when (v) {
    null -> JsonNull
    is JsonElement -> v
    is String -> JsonPrimitive(v)
    is Number -> JsonPrimitive(v)
    is Boolean -> JsonPrimitive(v)
    is List<*> -> buildJsonArray { v.forEach { add(toJson(it)) } }
    is Map<*, *> -> buildJsonObject { v.forEach { (k, x) -> put(k.toString(), toJson(x)) } }
    is Recurrence -> KernJson.encodeToJsonElement(v)
    else -> JsonPrimitive(v.toString())
}

/** Every endpoint the app uses, mirroring the web client. */
class Kern(val api: Api) {
    // ---- accounts
    suspend fun site(): SiteInfo = api.get<SiteInfo>("/site").also { api.learn(it) }
    /** With two-factor sign-in on, the server answers 401 + needs_code until a code (or recovery code) is sent. */
    suspend fun login(username: String, password: String, code: String = ""): SiteInfo =
        api.post<SiteInfo>("/auth/login", if (code.isBlank()) jsonOf("username" to username, "password" to password)
                                else jsonOf("username" to username, "password" to password, "code" to code.trim())).also { api.learn(it) }
    suspend fun signup(username: String, email: String, password: String): SiteInfo =
        api.post("/auth/signup", jsonOf("username" to username, "email" to email, "password" to password))
    suspend fun logout() { runCatching { api.raw("POST", "/auth/logout") }; api.cookieJar.clear() }
    suspend fun changePassword(current: String, new: String) { api.post<JsonObject>("/auth/password", jsonOf("current" to current, "new" to new)) }
    suspend fun updateEmail(email: String): User = api.patch("/auth/profile", jsonOf("email" to email))
    suspend fun adminUsers(): List<User> = api.get("/admin/users")
    suspend fun adminUpdate(id: Int, body: JsonObject): User = api.patch("/admin/users/$id", body)
    suspend fun adminCreate(username: String, password: String, admin: Boolean): User =
        api.post("/admin/users", jsonOf("username" to username, "password" to password, "is_admin" to admin))
    suspend fun adminDelete(id: Int) = api.delete("/admin/users/$id")

    // ---- documents
    suspend fun tree(): List<Doc> = api.get("/tree")
    suspend fun doc(id: String): DocPayload = api.get("/documents/$id")
    suspend fun createDoc(title: String = "", parent: String? = null, kind: String = "page", template: String? = null, id: String? = null): Doc =
        api.post("/documents", jsonOf("title" to title, "parent" to parent, "kind" to kind, "template" to template, "id" to id))
    suspend fun updateDoc(id: String, vararg fields: Pair<String, Any?>): Doc = api.patch("/documents/$id", jsonOf(*fields))
    suspend fun moveDoc(id: String, parent: String?, index: Int? = null): JsonObject = api.post("/documents/$id/move", jsonOf("parent" to parent, "index" to index))
    suspend fun duplicateDoc(id: String): Doc = api.post("/documents/$id/duplicate")
    suspend fun trashDoc(id: String): JsonObject = api.post("/documents/$id/trash")
    suspend fun restoreDoc(id: String): Doc = api.post("/documents/$id/restore")
    suspend fun deleteDoc(id: String) = api.delete("/documents/$id")
    suspend fun discardDoc(id: String) { runCatching { api.raw("POST", "/documents/$id/discard") } }
    suspend fun trash(): List<Doc> = api.get("/trash")
    suspend fun backlinks(id: String): List<BacklinkGroup> = api.get("/documents/$id/backlinks")
    suspend fun setProperty(doc: String, prop: String, value: Any?): JsonObject = api.put("/documents/$doc/properties/$prop", jsonOf("value" to value))

    suspend fun syncBlocks(doc: String, upserts: List<Block>, deletes: List<String>, base: String?): SyncResult =
        api.post("/documents/$doc/blocks/sync", buildJsonObject {
            put("upserts", JsonArray(upserts.map { KernJson.encodeToJsonElement(it) }))
            put("deletes", JsonArray(deletes.map { JsonPrimitive(it) }))
            if (base != null) put("base", base)
        })

    suspend fun search(q: String, kind: String? = null, limit: Int = 40): SearchResponse = api.get("/search" + qs("q" to q, "kind" to kind, "limit" to limit))
    suspend fun suggest(q: String, kinds: String = "doc,tag"): List<Suggestion> = api.get("/suggest" + qs("q" to q, "kinds" to kinds, "limit" to 12))

    // ---- tags
    suspend fun tags(): List<Tag> = api.get("/tags")
    suspend fun createTag(name: String): Tag = api.post("/tags", jsonOf("name" to name))
    suspend fun tag(id: String): JsonObject = api.get("/tags/$id")
    suspend fun deleteTag(id: String) = api.delete("/tags/$id")

    // ---- databases & templates
    suspend fun databases(): List<DbInfo> = api.get("/databases")
    suspend fun database(id: String): DbPayload = api.get("/databases/$id")
    suspend fun createDatabase(title: String, preset: String?): DbPayload = api.post("/databases", jsonOf("title" to title, "preset" to preset))
    suspend fun createEntry(db: String, title: String, values: Map<String, Any?> = emptyMap(), template: String? = null): Doc =
        api.post("/databases/$db/entries", jsonOf("title" to title, "values" to values, "template" to template))
    suspend fun templates(): List<Doc> = api.get("/templates")

    // ---- tasks
    suspend fun tasks(view: String, sort: String? = null, q: String? = null, project: String? = null, tag: String? = null): List<Task> =
        api.get("/tasks" + qs("view" to view, "today" to today(), "sort" to sort, "q" to q, "project" to project, "tag" to tag))
    suspend fun taskSummary(): TaskSummary = api.get("/tasks/summary" + qs("today" to today()))
    suspend fun createTask(title: String, due: String? = null, priority: Int = 0, tags: List<String> = emptyList(), recurrence: Recurrence? = null, project: String? = null, description: String = ""): Task =
        api.post("/tasks", jsonOf("title" to title, "due" to due, "priority" to priority, "tags" to tags, "recurrence" to recurrence, "project" to project, "description" to description))
    suspend fun updateTask(id: String, vararg fields: Pair<String, Any?>): Task = api.patch("/tasks/$id", jsonOf(*fields, "today" to today()))
    suspend fun deleteTask(id: String) = api.delete("/tasks/$id")

    // ---- flashcards
    suspend fun queue(deck: String? = null, doc: String? = null): CardQueue = api.get("/cards/queue" + qs("tzo" to tzo(), "deck" to deck, "doc" to doc))
    suspend fun review(card: String, rating: Int, ms: Long): Card = api.post("/cards/$card/review", jsonOf("rating" to rating, "duration_ms" to ms))
    suspend fun undoReview(): Card = api.post("/cards/undo")
    suspend fun cardStats(): CardStats = api.get("/cards/stats" + qs("tzo" to tzo()))
    suspend fun cardPage(offset: Int, limit: Int = 500): CardPage = api.get("/cards" + qs("offset" to offset, "limit" to limit))
    /** Every live card, a page at a time (capped so a huge collection stays quick). */
    suspend fun allCards(max: Int = 5000): List<Card> {
        val out = mutableListOf<Card>()
        while (out.size < max) {
            val p = cardPage(out.size)
            out += p.cards
            if (p.cards.isEmpty() || out.size >= p.total) break
        }
        return out
    }
    suspend fun decks(): List<Deck> = api.get("/decks" + qs("tzo" to tzo()))
    suspend fun createNote(kind: String, front: String, back: String, deck: String?): JsonObject =
        api.post("/notes", jsonOf("kind" to kind, "front" to front, "back" to back, "deck" to deck))

    // ---- intelligence
    suspend fun chats(): List<Chat> = api.get("/chats")
    suspend fun chat(id: String): Chat = api.get("/chats/$id")
    suspend fun createChat(): Chat = api.post("/chats")
    suspend fun deleteChat(id: String) = api.delete("/chats/$id")
    /** Answer a permission request: [decision] is "once", "chat" or "deny"; the turn then carries on. */
    suspend fun answerChatPermission(id: String, pendingId: String, decision: String): Chat =
        api.post("/chats/$id/permission", jsonOf("id" to pendingId, "decision" to decision))
    /** Take back an "Allow in this chat". */
    suspend fun revokeChatGrant(id: String, scope: String): Chat =
        api.decode(api.raw("DELETE", "/chats/$id/grants/$scope"))
    suspend fun sendChat(id: String, text: String, page: String? = null, mailThread: Long? = null): Chat =
        api.post("/chats/$id/message", if (mailThread != null) jsonOf("text" to text, "mail_thread" to mailThread) else jsonOf("text" to text, "page" to page))
    suspend fun aiConfig(): JsonObject = api.get("/ai/config")

    // ---- bookmarks
    suspend fun web(q: String? = null, kind: String? = null, tag: String? = null, show: String? = null): List<WebItem> =
        api.get("/web/list" + qs("q" to q, "kind" to kind, "tag" to tag, "show" to show))
    suspend fun webChanges(): WebChanges = api.get("/web/changes")
    suspend fun checkWeb(id: Long): WebItem = api.post("/web/$id/check")
    suspend fun webVersions(id: Long): List<WebVersion> = api.get("/web/$id/versions")
    suspend fun saveWebVersion(id: Long): WebVersion = api.post("/web/$id/versions")
    /** A saved version as HTML (served sandboxed, like the snapshot), for a WebView. */
    fun webVersionPage(id: Long, version: Long) = api.abs("/api/web/$id/versions/$version/page")!!
    suspend fun webItem(id: Long): WebItem = api.get("/web/$id")
    suspend fun addWeb(url: String, title: String = "", notes: String = ""): WebItem = api.post("/web/archive", jsonOf("url" to url, "title" to title, "notes" to notes))
    suspend fun updateWeb(id: Long, vararg fields: Pair<String, Any?>): WebItem = api.patch("/web/$id", jsonOf(*fields))
    suspend fun deleteWeb(id: Long) = api.delete("/web/$id")
    suspend fun refreshWeb(id: Long): WebItem = api.post("/web/$id/process")

    // ---- files & git
    suspend fun library(type: String? = null, q: String? = null): List<LibraryFile> = api.get("/library" + qs("type" to type, "q" to q, "usage" to "0"))
    suspend fun deleteFile(id: String) = api.delete("/library/$id")
    suspend fun repos(): List<Repo> = api.get("/git/repos")
    suspend fun repoTree(name: String, ref: String?, path: String): RepoTree = api.get("/git/repos/$name/tree" + qs("ref" to ref, "path" to path))
    suspend fun repoBlob(name: String, ref: String?, path: String): Blob = api.get("/git/repos/$name/blob" + qs("ref" to ref, "path" to path))
    suspend fun repoCommits(name: String, ref: String?): JsonObject = api.get("/git/repos/$name/commits" + qs("ref" to ref, "per" to 50))
    suspend fun createRepo(name: String, description: String): Repo = api.post("/git/repos", jsonOf("name" to name, "description" to description))

    // ---- apps (403 "not available for your account" when an administrator hasn't turned them on)
    suspend fun apps(): AppsList = parseApps(api.raw("GET", "/apps"))
    suspend fun app(slug: String): HostedApp = api.get("/apps/$slug")
    /** [action] is start, stop, restart or deploy; the answer is the app as it is afterwards. */
    suspend fun appAction(slug: String, action: String): HostedApp = api.post("/apps/$slug/$action")
    suspend fun appLogs(slug: String): AppLog = api.get("/apps/$slug/logs")

    // ---- mail (needs two-factor sign-in; /mail/account/status answers without it)
    suspend fun mailStatus(): MailStatus = api.get("/mail/account/status")
    suspend fun mailToday(): MailToday = api.get("/mail/today")
    suspend fun mailFolders(): MailFolders = api.get("/mail/folders")
    suspend fun mailThreads(view: String, q: String? = null, cursor: String? = null, unread: Boolean = false, category: String? = null): MailThreads =
        api.get("/mail/threads" + qs("view" to (if (q.isNullOrBlank()) view else null), "q" to q, "cursor" to cursor, "unread" to (if (unread) "1" else null), "category" to category))
    suspend fun mailThread(id: Long): MailThreadDetail = api.get("/mail/threads/$id")
    /** The change feed; with [wait] the server holds the request until something happens (long poll). */
    suspend fun mailChanges(since: Long?, wait: Int? = null): MailChanges =
        api.get("/mail/changes" + qs("since" to since, "wait" to wait))
    suspend fun mailCheckNow(): JsonObject = api.post("/mail/check")
    /** colors: "dark" or "light" fits the email to the theme on the server; null shows it as sent. */
    /** images: true forces remote images through the server's image proxy (the "Load images" button, even for risky mail); otherwise "auto": pictures show by default, except in high-risk mail. */
    suspend fun mailBody(id: Long, colors: String? = null, images: Boolean = false): MailBody =
        api.get("/mail/messages/$id/body" + qs("colors" to colors, "images" to if (images) "1" else "auto"))
    /** The owner's correction on how the private model sorted a message; the message is sorted again. */
    suspend fun mailPrivateFeedback(id: Long, text: String): PrivateFeedback = api.post("/mail/messages/$id/private-feedback", jsonOf("text" to text))
    suspend fun mailPackages(): MailPackages = api.get("/mail/packages")
    suspend fun mailPackageAction(id: Long, action: String): MailPackage = api.post("/mail/packages/$id", jsonOf("action" to action))
    suspend fun mailInfo(): MailInfo = api.get("/mail/info")
    // Contacts. A server from before contacts answers 404.
    suspend fun mailContacts(view: String, q: String = "", offset: Int = 0): MailContactList =
        api.get("/mail/contacts/list" + qs("view" to view, "q" to q, "offset" to offset))
    suspend fun mailSuggest(q: String): List<MailSuggestion> = api.get("/mail/contacts" + qs("q" to q))
    suspend fun mailContact(id: Long): MailContact = api.get("/mail/contacts/$id")
    suspend fun mailAddContact(address: String, name: String, phone: String = "", company: String = ""): MailContact =
        api.post("/mail/contacts", jsonOf("address" to address, "name" to name, "phone" to phone, "company" to company))
    /** Changes any of name, notes, phone, company, jobTitle, starred, saved, hidden and dismissed. */
    suspend fun mailChangeContact(id: Long, vararg changes: Pair<String, Any?>): MailContact =
        api.patch("/mail/contacts/$id", jsonOf(*changes))
    suspend fun mailRemoveContact(id: Long) = api.delete("/mail/contacts/$id")
    suspend fun mailSetContactPhoto(id: Long, jpeg: ByteArray): MailContact =
        api.decode(api.raw("POST", "/mail/contacts/$id/photo", api.fileBody("photo.jpg", "image/jpeg", jpeg)))
    suspend fun mailRemoveContactPhoto(id: Long): MailContact = api.decode(api.raw("DELETE", "/mail/contacts/$id/photo"))
    /** Address -> picture version, for every address that has a picture. */
    suspend fun mailAvatars(): Map<String, Int> = api.get("/mail/avatars")
    /** A message from [addr] was opened and it has no picture: the server looks for one now. */
    suspend fun mailWantPhoto(addr: String) { api.post<JsonObject>("/mail/avatar/want", jsonOf("addr" to addr)) }
    suspend fun mailSender(addr: String): MailSender = api.get("/mail/senders" + qs("addr" to addr))
    suspend fun mailAction(ids: List<Long>, action: String, vararg extra: Pair<String, Any?>): JsonObject =
        api.post("/mail/threads/actions", jsonOf("ids" to ids, "action" to action, *extra))
    suspend fun mailTask(thread: Long, title: String, due: String?): Task =
        api.post("/mail/threads/$thread/task", jsonOf("title" to title, "due" to due))
    suspend fun mailOpen(key: String): MailOpen = api.get("/mail/open" + qs("key" to key))
    suspend fun mailPrefill(message: Long, mode: String): MailPrefill = api.get("/mail/compose/prefill" + qs("message" to message, "mode" to mode))
    suspend fun mailDraft(id: Long): MailDraft = api.get("/mail/drafts/$id")
    /** The draft behind a message in the Drafts folder, so it can be edited and sent. */
    suspend fun mailDraftOf(message: Long): MailDraft = api.get("/mail/messages/$message/draft")
    /** Creates the draft (id null) or updates it; [toServer] also puts a copy in the server's Drafts folder. */
    suspend fun mailSaveDraft(id: Long?, fields: MailDraft, toServer: Boolean = false): MailDraft {
        fun addrs(l: List<MailAddr>) = l.map { mapOf("name" to it.name, "addr" to it.addr) }
        val body = jsonOf("to" to addrs(fields.to), "cc" to addrs(fields.cc), "bcc" to addrs(fields.bcc),
            "subject" to fields.subject, "bodyHtml" to fields.bodyHtml, "from" to fields.from)
        if (id != null) return api.patch("/mail/drafts/$id", JsonObject(body + ("saveToServer" to JsonPrimitive(toServer))))
        val d: MailDraft = api.post("/mail/drafts", JsonObject(body + jsonOf("mode" to fields.mode, "inReplyTo" to fields.inReplyTo)))
        return if (toServer) api.patch("/mail/drafts/${d.id}", jsonOf("saveToServer" to true)) else d
    }
    /** Sends after the server's undo delay. */
    suspend fun mailSendDraft(id: Long): MailDraft = api.post("/mail/drafts/$id/send")
    suspend fun mailUndoSend(id: Long): MailDraft = api.post("/mail/drafts/$id/undo")
    suspend fun mailDeleteDraft(id: Long) = api.delete("/mail/drafts/$id")

    // ---- misc
    suspend fun settings(): JsonObject = api.get("/settings")
    suspend fun storage(): Storage = api.get("/storage")
}
