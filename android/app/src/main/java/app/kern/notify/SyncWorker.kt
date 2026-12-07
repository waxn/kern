package app.kern.notify

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import app.kern.app
import app.kern.data.ApiError
import app.kern.data.WebItem
import app.kern.widget.Widgets
import java.time.LocalDate
import java.time.LocalTime
import java.util.concurrent.TimeUnit

/**
 * Runs about every 15 minutes: refreshes what the widgets show and reminds about tasks due today
 * (once a day after the chosen hour) and flashcards that are due (again after a cooldown, until
 * the quiet hour). Also notifies when a watched bookmark has a new change.
 */
class SyncWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val a = applicationContext.app
        if (a.settings.user == null) return Result.success()
        val notify = inputData.getBoolean(KEY_NOTIFY, true)
        if (app.kern.BuildConfig.MAIL_APP) {
            // Kern Mail: a backstop for the push connection (Doze, a killed service).
            MailPushService.sync(applicationContext)
            if (notify && !a.settings.mailPush) runCatching { checkMail(applicationContext) }
            return Result.success()
        }
        try {
            refresh(applicationContext)
            if (notify) remind(applicationContext)
            if (notify) runCatching { watchChanges(applicationContext) }
            if (notify && !mailAppInstalled(applicationContext)) runCatching { checkMail(applicationContext) }
        } catch (e: ApiError) {
            return if (e.status == 0) Result.retry() else Result.success()
        }
        return Result.success()
    }

    companion object {
        private const val KEY_NOTIFY = "notify"

        fun schedule(ctx: Context) {
            val req = PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build()
            WorkManager.getInstance(ctx).enqueueUniquePeriodicWork("kern-sync", ExistingPeriodicWorkPolicy.UPDATE, req)
        }

        fun cancel(ctx: Context) = WorkManager.getInstance(ctx).cancelAllWork()

        /** Refresh widgets soon after something changed in the app (no reminders). */
        fun refreshSoon(ctx: Context) {
            val req = OneTimeWorkRequestBuilder<SyncWorker>()
                .setInputData(workDataOf(KEY_NOTIFY to false))
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build()
            WorkManager.getInstance(ctx).enqueueUniqueWork("kern-refresh", ExistingWorkPolicy.REPLACE, req)
        }

        suspend fun refresh(ctx: Context) {
            val a = ctx.app
            val k = a.kern
            val tasks = k.tasks("today")
            a.settings.cachedTasks = tasks
            runCatching { k.queue() }.getOrNull()?.let {
                a.settings.cachedDue = it.counts.review + it.counts.learning
                a.settings.cachedNew = it.counts.new
            }
            runCatching { k.tree() }.getOrNull()?.let { docs ->
                val live = docs.filter { !it.isArchived && it.entryOf == null && !it.empty }
                val fav = live.filter { it.isFavorite }
                val recent = live.filter { !it.isFavorite && it.lastOpenedAt != null }.sortedByDescending { it.lastOpenedAt }
                a.settings.cachedDocs = (fav + recent).take(12)
            }
            a.settings.cachedAt = System.currentTimeMillis()
            Widgets.updateAll(ctx)
        }

        /**
         * Whether to nudge about due flashcards now: once a day when [everyMin] is 0, otherwise
         * whenever [everyMin] minutes have passed since the last reminder or study session.
         */
        fun cardsReminderDue(now: Long, lastNudge: Long, everyMin: Int, sentToday: Boolean): Boolean =
            if (everyMin <= 0) !sentToday else now - lastNudge >= everyMin * 60_000L

        /** A notification for a bookmark the watcher found a change on. */
        data class WebNotice(val id: Long, val title: String, val text: String)

        /**
         * Which of the [changed] bookmarks (`/web/list?show=changed`) have more unseen changes
         * than at the last check ([before], bookmark id → unseen count), as notifications.
         */
        fun webNotices(before: Map<Long, Int>, changed: List<WebItem>): List<WebNotice> =
            changed.filter { it.unseen > (before[it.id] ?: 0) }.map { w ->
                val name = w.title.ifBlank { w.url.substringAfter("://").substringBefore('/').removePrefix("www.") }
                val m = w.monitor
                when (m?.watching) {
                    "posts" -> WebNotice(w.id, "New post on $name", if (w.unseen > 1) "${w.unseen} updates since you last looked" else "Tap to see what's new")
                    "price" -> WebNotice(w.id, "Price changed on $name", if (m.priceText.isNotBlank()) "Now ${m.priceText}" else "Tap to see the new price")
                    else -> WebNotice(w.id, "$name changed", if (w.unseen > 1) "${w.unseen} changes since you last looked" else "Tap to see what changed")
                }
            }

        /** Kern Mail is installed: it notifies about mail, so Kern doesn't as well. */
        fun mailAppInstalled(ctx: Context): Boolean = runCatching {
            ctx.packageManager.getPackageInfo(app.kern.BuildConfig.OTHER_APP, 0); !app.kern.BuildConfig.MAIL_APP
        }.getOrDefault(false)

        /** "New mail" when the Inbox has more unread conversations than at the last check. */
        suspend fun checkMail(ctx: Context) {
            val s = ctx.app.settings
            val t = runCatching { ctx.app.kern.mailToday() }.getOrNull()
            if (t == null || !t.connected) { s.mailUnread = null; return }
            val before = s.mailUnread
            // Primary only (a setting): count just the Primary tab's unread conversations.
            val unread = if (s.mailPrimaryOnly) runCatching { ctx.app.kern.mailFolders().tabs["primary"]?.unread }.getOrNull() ?: return else t.unread
            if (before != null && unread > before) Notifications.showMail(ctx, unread - before)
            if (unread == 0) Notifications.cancel(ctx, Notifications.ID_MAIL) // read elsewhere
            s.mailUnread = unread
        }

        /** Polls the watched bookmarks and notifies about each one with a new change. */
        suspend fun watchChanges(ctx: Context) {
            val a = ctx.app
            val s = a.settings
            val before = s.webUnseen
            if (a.kern.webChanges().changed == 0) {
                if (!before.isNullOrEmpty()) before.keys.forEach { Notifications.cancel(ctx, Notifications.webId(it)) }
                s.webUnseen = emptyMap()
                return
            }
            val changed = a.kern.web(show = "changed")
            if (before != null) webNotices(before, changed).take(5).forEach { Notifications.showWebChange(ctx, it) }
            // Ones looked at since (no longer unseen) drop their notification too.
            before?.keys?.filter { id -> changed.none { it.id == id } }?.forEach { Notifications.cancel(ctx, Notifications.webId(it)) }
            s.webUnseen = changed.associate { it.id to it.unseen }
        }

        fun remind(ctx: Context) {
            val s = ctx.app.settings
            val today = LocalDate.now()
            val day = today.toString()
            val hour = LocalTime.now().hour
            // The window may run past midnight (start 20, quiet after 2); equal hours mean no window.
            val inWindow = if (s.notifyHour <= s.quietHour) hour >= s.notifyHour && hour < s.quietHour
                else hour >= s.notifyHour || hour < s.quietHour
            if (!inWindow) return
            if (today.dayOfWeek.value !in s.reminderDays) return
            if (s.notifyTasks && !s.sentToday("tasks", day)) {
                val due = s.cachedTasks.filter { t ->
                    !t.done && t.priority >= s.tasksMinPriority && (s.tasksIncludeOverdue || (t.due ?: day) >= day)
                }
                if (due.isNotEmpty()) Notifications.showTasks(ctx, due)
                s.markSent("tasks", day)
            }
            val waiting = s.cachedDue + if (s.cardsIncludeNew) s.cachedNew else 0
            if (s.notifyCards && waiting >= s.cardsMin) {
                if (cardsReminderDue(System.currentTimeMillis(), s.cardsLastNudge, s.cardsEveryMin, s.sentToday("cards", day))) {
                    Notifications.showCards(ctx, s.cachedDue, if (s.cardsIncludeNew) s.cachedNew else 0)
                    s.markSent("cards", day)
                    s.cardsLastNudge = System.currentTimeMillis()
                }
            } else if (waiting == 0) {
                Notifications.cancel(ctx, Notifications.ID_CARDS) // nothing left to study
            }
        }
    }
}
