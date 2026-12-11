package app.kern.ui.screens

import android.text.format.DateFormat
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.ChevronLeft
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.kern.data.ApiError
import app.kern.data.KernJson
import app.kern.data.Task
import app.kern.data.jsonOf
import app.kern.data.qs
import app.kern.data.str
import app.kern.ui.Nav
import app.kern.ui.Workspace
import app.kern.ui.components.ErrorState
import app.kern.ui.components.KField
import app.kern.ui.components.KTopBar
import app.kern.ui.components.LocalSnack
import app.kern.ui.theme.kern
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.YearMonth
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.time.format.TextStyle
import java.time.temporal.WeekFields
import java.util.Locale

/**
 * One occurrence from GET /calendar. Every event is an instant that is shown in this device's zone;
 * an all-day one starts at local midnight and ends at the midnight after its last day.
 */
private class CalEvent(
    val key: String,
    val id: Long,
    val title: String,
    val allDay: Boolean,
    val start: ZonedDateTime,
    val end: ZonedDateTime,
    val location: String,
    val notes: String,
    val repeats: Boolean,
    /** The repeat rule as the server names it: day, week, month or year (empty when the event does not repeat). */
    val freq: String = "",
    val interval: Int = 1,
) {
    /** Whether this occurrence falls on [day] (a timed event that runs over midnight counts on both days). */
    fun covers(day: LocalDate, zone: ZoneId): Boolean {
        if (allDay) return !day.isBefore(start.toLocalDate()) && !day.isAfter(end.toLocalDate())
        val dayStart = day.atStartOfDay(zone)
        val dayEnd = day.plusDays(1).atStartOfDay(zone)
        return start.isBefore(dayEnd) && (end.isAfter(dayStart) || !start.isBefore(dayStart))
    }
}

/** What the add/edit dialog holds. */
private data class CalDraft(
    val id: Long?,
    val title: String,
    val location: String,
    val notes: String,
    val allDay: Boolean,
    val date: LocalDate,
    val endDate: LocalDate,
    val startTime: LocalTime,
    val endTime: LocalTime,
    val repeats: Boolean,
    val freq: String = "",
    val interval: Int = 1,
)

private enum class CalPick { NONE, DATE, END_DATE, START_TIME, END_TIME }

/**
 * Month grid and the agenda for the selected day: events and tasks that are due, from GET /calendar. Only the
 * visible month is fetched. Nothing here schedules alarms or notifications.
 */
@Composable
fun CalendarScreen(ws: Workspace, nav: Nav) {
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val zone = ZoneId.systemDefault()
    val firstDow = remember { WeekFields.of(Locale.getDefault()).firstDayOfWeek }
    var month by remember { mutableStateOf(YearMonth.now()) }
    var selected by remember { mutableStateOf(LocalDate.now()) }
    var rows by remember { mutableStateOf<List<CalEvent>>(emptyList()) }
    var tasks by remember { mutableStateOf<List<Task>>(emptyList()) }
    var draft by remember { mutableStateOf("") }
    // The month the rows were fetched for: rows from another month never show on this grid.
    var rowsMonth by remember { mutableStateOf<YearMonth?>(null) }
    var loading by remember { mutableStateOf(true) }
    var error by remember { mutableStateOf<String?>(null) }
    var attempt by remember { mutableStateOf(0) }
    var dialog by remember { mutableStateOf<CalDraft?>(null) }
    // A save or delete in flight: a second tap must not POST the same event again.
    var saving by remember { mutableStateOf(false) }

    LaunchedEffect(month, attempt) {
        loading = true
        error = null
        try {
            val (e, t) = loadCalendarMonth(ws, month, zone)
            rows = e
            tasks = t
            rowsMonth = month
            loading = false
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            error = calError(e)
            loading = false
        }
    }

    fun shiftMonth(delta: Long) {
        month = month.plusMonths(delta)
        selected = month.atDay(minOf(selected.dayOfMonth, month.lengthOfMonth()))
    }

    fun save(d: CalDraft) {
        if (saving) return
        val base = dialog ?: return
        // Timing goes out only when it changed (or for a new event). The server re-anchors a repeating
        // event to the start it is given, so a title edit must not resend an occurrence's time.
        val timing = base.id == null || d.allDay != base.allDay || d.date != base.date || d.endDate != base.endDate ||
            d.startTime != base.startTime || d.endTime != base.endTime
        // Same rule as the server: an end before the start is refused; an equal end is fine.
        if (timing && !d.allDay && d.endTime.isBefore(d.startTime)) {
            snack.show("An event can't end before it starts.")
            return
        }
        saving = true
        scope.launch {
            try {
                val body = calPayload(d, zone, timing)
                if (d.id == null) ws.kern.api.post<JsonObject>("/calendar/events", body)
                else ws.kern.api.patch<JsonObject>("/calendar/events/${d.id}", body)
                dialog = null
                attempt++
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                snack.show(calError(e))
            } finally {
                saving = false
            }
        }
    }

    fun delete(id: Long) {
        if (saving) return
        saving = true
        scope.launch {
            try {
                ws.kern.api.delete("/calendar/events/$id")
                dialog = null
                attempt++
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                snack.show(calError(e))
            } finally {
                saving = false
            }
        }
    }

    fun toggleTask(t: Task) {
        tasks = tasks.map { if (it.id == t.id) it.copy(done = !t.done) else it }
        scope.launch {
            try {
                ws.kern.updateTask(t.id, "done" to !t.done)
                if (t.recurrence != null) attempt++ // a repeating task moves to its next day
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                tasks = tasks.map { if (it.id == t.id) it.copy(done = t.done) else it }
                snack.show(calError(e))
            }
        }
    }

    fun addTask() {
        val title = draft.trim()
        if (title.isEmpty() || saving) return
        saving = true
        draft = ""
        scope.launch {
            try {
                ws.kern.createTask(title, due = selected.toString())
                attempt++
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                draft = title
                snack.show(calError(e))
            } finally {
                saving = false
            }
        }
    }

    val visible = if (rowsMonth == month) rows else emptyList()
    val visibleTasks = if (rowsMonth == month) tasks else emptyList()
    val todayKey = LocalDate.now().toString()
    val k = kern
    Column(Modifier.fillMaxSize().background(k.bg).statusBarsPadding().navigationBarsPadding()) {
        KTopBar("Calendar", onBack = { nav.back() }) {
            TextButton(onClick = { month = YearMonth.now(); selected = LocalDate.now() }) { Text("Today", color = k.accent) }
            IconButton(onClick = { dialog = newCalDraft(selected) }) { Icon(Icons.Outlined.Add, "New event", tint = k.accent) }
        }
        if (loading) LinearProgressIndicator(Modifier.fillMaxWidth(), color = k.accent, trackColor = k.surface2)

        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { shiftMonth(-1) }) { Icon(Icons.Outlined.ChevronLeft, "Previous month", tint = k.text2) }
            Text(
                month.format(DateTimeFormatter.ofPattern("LLLL yyyy", Locale.getDefault())),
                style = MaterialTheme.typography.titleMedium, color = k.text, textAlign = TextAlign.Center, modifier = Modifier.weight(1f),
            )
            IconButton(onClick = { shiftMonth(1) }) { Icon(Icons.Outlined.ChevronRight, "Next month", tint = k.text2) }
        }

        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp)) {
            for (i in 0 until 7) {
                val dow: DayOfWeek = firstDow.plus(i.toLong())
                Text(dow.getDisplayName(TextStyle.NARROW, Locale.getDefault()), style = MaterialTheme.typography.labelSmall, color = k.text3,
                    textAlign = TextAlign.Center, modifier = Modifier.weight(1f))
            }
        }

        val lead = (month.atDay(1).dayOfWeek.value - firstDow.value + 7) % 7
        val days = month.lengthOfMonth()
        val weeks = (lead + days + 6) / 7
        Column(Modifier.padding(horizontal = 8.dp)) {
            for (w in 0 until weeks) {
                Row(Modifier.fillMaxWidth()) {
                    for (c in 0 until 7) {
                        val index = w * 7 + c - lead
                        Box(Modifier.weight(1f).height(52.dp), contentAlignment = Alignment.Center) {
                            if (index in 0 until days) {
                                val day = month.atDay(index + 1)
                                val isSelected = day == selected
                                val isToday = day == LocalDate.now()
                                val hasEvent = visible.any { it.covers(day, zone) }
                                val dayTasks = visibleTasks.filter { it.due == day.toString() }
                                val hasTask = dayTasks.isNotEmpty()
                                val late = dayTasks.any { !it.done && day.toString() < todayKey }
                                Column(
                                    Modifier.fillMaxSize().clickable { selected = day },
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.Center,
                                ) {
                                    Box(
                                        Modifier.size(30.dp).daySelection(isSelected, isToday, k.accent),
                                        contentAlignment = Alignment.Center,
                                    ) {
                                        Text(
                                            "${index + 1}",
                                            style = MaterialTheme.typography.bodyMedium,
                                            color = if (isSelected) k.onAccent else k.text,
                                            fontWeight = if (isToday) FontWeight.SemiBold else FontWeight.Normal,
                                        )
                                    }
                                    Spacer(Modifier.height(3.dp))
                                    Row(horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                                        Box(Modifier.size(5.dp).background(if (hasEvent) k.accent else Color.Transparent, CircleShape))
                                        Box(Modifier.size(5.dp).background(if (hasTask) (if (late) k.danger else k.green) else Color.Transparent, CircleShape))
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp, top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(
                selected.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.FULL)),
                style = MaterialTheme.typography.titleSmall, color = k.text, modifier = Modifier.weight(1f),
            )
            IconButton(onClick = { dialog = newCalDraft(selected) }) { Icon(Icons.Outlined.Add, "Add event on this day", tint = k.accent) }
        }

        val dayRows = visible.filter { it.covers(selected, zone) }.sortedWith(compareBy<CalEvent>({ !it.allDay }, { it.start.toInstant() }))
        val dayTasks = visibleTasks.filter { it.due == selected.toString() }.sortedBy { it.done }
        val err = error
        // Adding a task here puts it on the selected day, so the calendar and the task list are one thing.
        KField(
            draft, { draft = it }, "Add a task for this day", Modifier.padding(horizontal = 16.dp, vertical = 6.dp),
            keyboard = KeyboardOptions(imeAction = ImeAction.Done),
            actions = KeyboardActions(onDone = { addTask() }),
        )
        when {
            err != null -> ErrorState(err) { attempt++ }
            dayRows.isEmpty() && dayTasks.isEmpty() && !loading -> Text("Nothing on this day.", style = MaterialTheme.typography.bodyMedium, color = k.text3,
                modifier = Modifier.padding(horizontal = 16.dp, vertical = 12.dp))
            else -> LazyColumn(Modifier.weight(1f).fillMaxWidth()) {
                items(dayRows) { e -> CalEventRow(e) { dialog = draftFor(e) } }
                items(dayTasks, key = { it.id }) { t -> TaskRow(t, onToggle = { toggleTask(t) }, onClick = { nav.go("tasks?task=${t.id}") }) }
            }
        }
    }

    dialog?.let { d ->
        CalEventDialog(
            initial = d,
            busy = saving,
            onDismiss = { dialog = null },
            onSave = { save(it) },
            onDelete = d.id?.let { id -> { delete(id) } },
        )
    }
}

/** A day number's highlight: an accent circle when selected, an outline when it is today. */
private fun Modifier.daySelection(selected: Boolean, today: Boolean, accent: Color): Modifier = when {
    selected -> this.background(accent, CircleShape)
    today -> this.border(1.dp, accent, CircleShape)
    else -> this
}

@Composable
private fun CalEventRow(e: CalEvent, onClick: () -> Unit) {
    val k = kern
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 10.dp), verticalAlignment = Alignment.Top) {
        Text(
            if (e.allDay) "All day" else e.start.format(DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT)),
            style = MaterialTheme.typography.labelMedium, color = k.accent, modifier = Modifier.width(78.dp),
        )
        Column(Modifier.weight(1f)) {
            Text(e.title, style = MaterialTheme.typography.bodyLarge, color = k.text, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val sub = listOfNotNull(e.location.takeIf { it.isNotBlank() }, if (e.repeats) "Repeats" else null).joinToString(" · ")
            if (sub.isNotEmpty()) Text(sub, style = MaterialTheme.typography.bodySmall, color = k.text3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun CalPickRow(label: String, value: String, onClick: () -> Unit) {
    val k = kern
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = MaterialTheme.typography.bodyLarge, color = k.text2, modifier = Modifier.weight(1f))
        Text(value, style = MaterialTheme.typography.bodyLarge, color = k.accent)
    }
}

/** Add or edit one event. Date and time pick through the Material pickers; the parent saves or deletes. */
@Composable
private fun CalEventDialog(initial: CalDraft, busy: Boolean, onDismiss: () -> Unit, onSave: (CalDraft) -> Unit, onDelete: (() -> Unit)?) {
    val k = kern
    val ctx = LocalContext.current
    val is24 = DateFormat.is24HourFormat(ctx)
    var title by remember { mutableStateOf(initial.title) }
    var location by remember { mutableStateOf(initial.location) }
    var notes by remember { mutableStateOf(initial.notes) }
    var allDay by remember { mutableStateOf(initial.allDay) }
    var date by remember { mutableStateOf(initial.date) }
    var endDate by remember { mutableStateOf(initial.endDate) }
    var startTime by remember { mutableStateOf(initial.startTime) }
    var endTime by remember { mutableStateOf(initial.endTime) }
    var picking by remember { mutableStateOf(CalPick.NONE) }
    var freq by remember { mutableStateOf(initial.freq) }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(if (initial.id == null) "New event" else "Edit event") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                KField(title, { title = it }, "Title")
                KField(location, { location = it }, "Location")
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("All day", style = MaterialTheme.typography.bodyLarge, color = k.text, modifier = Modifier.weight(1f))
                    Switch(allDay, { allDay = it },
                        colors = SwitchDefaults.colors(checkedTrackColor = k.accent, checkedThumbColor = k.onAccent))
                }
                CalPickRow(if (allDay) "Starts" else "Date", calDateText(date)) { picking = CalPick.DATE }
                if (allDay) CalPickRow("Ends", calDateText(maxOf(endDate, date))) { picking = CalPick.END_DATE }
                else {
                    CalPickRow("Starts", calTimeText(startTime, is24)) { picking = CalPick.START_TIME }
                    CalPickRow("Ends", calTimeText(endTime, is24)) { picking = CalPick.END_TIME }
                }
                CalRepeatChips(freq) { freq = it }
                KField(notes, { notes = it }, "Notes", singleLine = false, minLines = 3)
                if (initial.repeats) {
                    Text("This event repeats. Changes and deleting apply to the whole series.",
                        style = MaterialTheme.typography.bodySmall, color = k.text3)
                }
            }
        },
        confirmButton = {
            TextButton(
                enabled = title.isNotBlank() && !busy,
                onClick = {
                    onSave(CalDraft(
                        id = initial.id, title = title.trim(), location = location.trim(), notes = notes.trim(), allDay = allDay,
                        date = date, endDate = maxOf(endDate, date), startTime = startTime, endTime = endTime, repeats = initial.repeats,
                        freq = freq, interval = initial.interval,
                    ))
                },
            ) { Text("Save", color = if (title.isNotBlank() && !busy) k.accent else k.text3) }
        },
        dismissButton = {
            Row {
                if (onDelete != null) TextButton(onClick = onDelete, enabled = !busy) { Text("Delete", color = k.danger) }
                TextButton(onClick = onDismiss) { Text("Cancel", color = k.text2) }
            }
        },
    )

    // The pickers open over the dialog; the date one copies TasksScreen's UTC-millis round trip.
    when (picking) {
        CalPick.NONE -> {}
        CalPick.DATE, CalPick.END_DATE -> {
            val which = picking
            val target = if (which == CalPick.DATE) date else endDate
            val state = rememberDatePickerState(initialSelectedDateMillis = target.atStartOfDay().toInstant(ZoneOffset.UTC).toEpochMilli())
            DatePickerDialog(
                onDismissRequest = { picking = CalPick.NONE },
                confirmButton = {
                    TextButton(onClick = {
                        state.selectedDateMillis?.let { millis ->
                            val picked = java.time.Instant.ofEpochMilli(millis).atZone(ZoneOffset.UTC).toLocalDate()
                            if (which == CalPick.DATE) date = picked else endDate = picked
                        }
                        picking = CalPick.NONE
                    }) { Text("Set", color = k.accent) }
                },
                dismissButton = { TextButton(onClick = { picking = CalPick.NONE }) { Text("Cancel", color = k.text2) } },
            ) { DatePicker(state) }
        }
        CalPick.START_TIME, CalPick.END_TIME -> {
            val which = picking
            val target = if (which == CalPick.START_TIME) startTime else endTime
            val state = rememberTimePickerState(initialHour = target.hour, initialMinute = target.minute, is24Hour = is24)
            AlertDialog(
                onDismissRequest = { picking = CalPick.NONE },
                title = { Text(if (which == CalPick.START_TIME) "Starts" else "Ends") },
                text = { TimePicker(state = state) },
                confirmButton = {
                    TextButton(onClick = {
                        val t = LocalTime.of(state.hour, state.minute)
                        if (which == CalPick.START_TIME) startTime = t else endTime = t
                        picking = CalPick.NONE
                    }) { Text("Set", color = k.accent) }
                },
                dismissButton = { TextButton(onClick = { picking = CalPick.NONE }) { Text("Cancel", color = k.text2) } },
            )
        }
    }
}

/** How often an event repeats. The values are the server's: day, week, month, year. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CalRepeatChips(freq: String, onPick: (String) -> Unit) {
    val k = kern
    Text("Repeats", style = MaterialTheme.typography.labelMedium, color = k.text3, modifier = Modifier.padding(top = 4.dp))
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        for ((value, label) in listOf("" to "Never", "day" to "Daily", "week" to "Weekly", "month" to "Monthly", "year" to "Yearly")) {
            FilterChip(
                selected = freq == value, onClick = { onPick(value) }, label = { Text(label) },
                colors = FilterChipDefaults.filterChipColors(selectedContainerColor = k.accent, selectedLabelColor = k.onAccent),
            )
        }
    }
}

private fun calDateText(d: LocalDate): String = d.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM))

private fun calTimeText(t: LocalTime, is24: Boolean): String =
    t.format(DateTimeFormatter.ofPattern(if (is24) "HH:mm" else "h:mm a", Locale.getDefault()))

private fun newCalDraft(day: LocalDate) = CalDraft(
    id = null, title = "", location = "", notes = "", allDay = false,
    date = day, endDate = day, startTime = LocalTime.of(9, 0), endTime = LocalTime.of(10, 0), repeats = false,
)

/** The editor's starting values for an existing occurrence. Timed events that end on another day show their end time on the start day. */
private fun draftFor(e: CalEvent): CalDraft {
    val startDate = e.start.toLocalDate()
    val endTime = if (e.allDay || e.end.toLocalDate() == startDate) e.end.toLocalTime() else e.start.toLocalTime().plusHours(1)
    return CalDraft(
        id = e.id, title = e.title, location = e.location, notes = e.notes, allDay = e.allDay,
        date = startDate, endDate = e.end.toLocalDate(), startTime = e.start.toLocalTime(), endTime = endTime, repeats = e.repeats,
        freq = e.freq, interval = e.interval,
    )
}

/**
 * Request body for POST and PATCH. The timing keys are left out when [timing] is false, so a PATCH
 * that only renames an event doesn't touch its start or end. All-day events run from midnight to the
 * midnight after their last day, the way the web calendar writes them.
 */
private fun calPayload(d: CalDraft, zone: ZoneId, timing: Boolean): JsonObject {
    val fields = mutableListOf<Pair<String, Any?>>("title" to d.title, "location" to d.location, "notes" to d.notes,
        "recurrence" to if (d.freq.isEmpty()) null else mapOf("freq" to d.freq, "interval" to d.interval.coerceAtLeast(1)))
    if (timing) {
        val (start, end) = if (d.allDay) {
            d.date.atStartOfDay(zone) to maxOf(d.endDate, d.date).plusDays(1).atStartOfDay(zone)
        } else {
            ZonedDateTime.of(d.date, d.startTime, zone) to ZonedDateTime.of(d.date, d.endTime, zone)
        }
        fields += "all_day" to d.allDay
        fields += "start" to calIso(start)
        fields += "end" to calIso(end)
    }
    return jsonOf(*fields.toTypedArray())
}

/** ISO 8601 with the offset, e.g. 2026-12-10T09:00:00+01:00, which the server reads as an aware datetime. */
private fun calIso(z: ZonedDateTime): String = z.toOffsetDateTime().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)

/** Fetches the events and the tasks due in [month]: its first day to the first day of the next (the server's `to` is exclusive). */
private suspend fun loadCalendarMonth(ws: Workspace, month: YearMonth, zone: ZoneId): Pair<List<CalEvent>, List<Task>> {
    val res = ws.kern.api.get<JsonObject>("/calendar" + qs("from" to month.atDay(1).toString(), "to" to month.plusMonths(1).atDay(1).toString()))
    val events = (res["events"] as? JsonArray).orEmpty().mapNotNull { (it as? JsonObject)?.let(::calEvent) }
    val tasks = (res["tasks"] as? JsonArray).orEmpty().mapNotNull { runCatching { KernJson.decodeFromJsonElement(Task.serializer(), it) }.getOrNull() }
    return events to tasks
}

private fun calEvent(o: JsonObject): CalEvent? {
    val id = o.str("id")?.toLongOrNull() ?: return null
    val zone = ZoneId.systemDefault()
    val allDay = (o["all_day"] as? JsonPrimitive)?.booleanOrNull == true
    // A repeating event's `start`/`end` are the series' first occurrence; the occurrence fields are this one.
    val startRaw = calParse(o.str("occurrence_start") ?: o.str("start")) ?: return null
    val endKey = if ("occurrence_start" in o) "occurrence_end" else "end"
    val endRaw = calParse(o.str(endKey))
    val start: ZonedDateTime
    val end: ZonedDateTime
    if (allDay) {
        // Stored as local midnight (an instant); the end is the midnight after the last day, or an older 23:59 on it.
        val s0 = startRaw.atZoneSameInstant(zone)
        val startDate = s0.toLocalDate()
        val e0 = endRaw?.atZoneSameInstant(zone)
        val lastDate = when {
            e0 == null || !e0.isAfter(s0) -> startDate
            e0.toLocalTime() == LocalTime.MIDNIGHT -> e0.toLocalDate().minusDays(1)
            else -> e0.toLocalDate()
        }
        start = startDate.atStartOfDay(zone)
        end = maxOf(lastDate, startDate).atStartOfDay(zone)
    } else {
        start = startRaw.atZoneSameInstant(zone)
        end = endRaw?.atZoneSameInstant(zone) ?: start
    }
    val rule = o["recurrence"] as? JsonObject
    val repeats = rule != null
    return CalEvent(
        key = "$id|${o.str("occurrence_start") ?: o.str("start")}",
        id = id,
        title = o.str("title").orEmpty().ifBlank { "(untitled)" },
        allDay = allDay,
        start = start,
        end = end,
        location = o.str("location").orEmpty(),
        notes = o.str("notes").orEmpty(),
        repeats = repeats,
        freq = rule.str("freq").orEmpty(),
        interval = rule.str("interval")?.toIntOrNull() ?: 1,
    )
}

/** An offset datetime, a naive datetime (read as this device's zone) or a bare date (midnight). */
private fun calParse(s: String?): OffsetDateTime? {
    val text = s?.trim()?.takeIf { it.isNotEmpty() } ?: return null
    return runCatching { OffsetDateTime.parse(text) }.getOrNull()
        ?: runCatching { LocalDateTime.parse(text).atZone(ZoneId.systemDefault()).toOffsetDateTime() }.getOrNull()
        ?: runCatching { LocalDate.parse(text).atStartOfDay(ZoneId.systemDefault()).toOffsetDateTime() }.getOrNull()
}

private fun calError(e: Exception): String =
    if (e is ApiError && e.status == 404) "Your Kern server doesn't have the calendar yet. Update it, then try again."
    else e.message ?: "Something went wrong."
