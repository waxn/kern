package app.kern.ui.screens

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Send
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewmodel.compose.viewModel
import app.kern.data.ApiError
import app.kern.data.jsonOf
import app.kern.data.str
import app.kern.ui.Nav
import app.kern.ui.Workspace
import app.kern.ui.components.KTopBar
import app.kern.ui.components.LocalSnack
import app.kern.ui.components.Sparkle
import app.kern.ui.theme.kern
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull

/** One message in the chat. */
internal class AiChatTurn(
    val role: String,
    val text: String,
    /** Assistant replies only: true when a model on the user's own server answered. */
    val local: Boolean? = null,
    val sources: List<AiChatSource> = emptyList(),
    /** What the model reasoned, when it showed that, and what it looked up on the way. */
    val thinking: String = "",
    val steps: List<AiChatStep> = emptyList(),
    val seconds: Double? = null,
)

internal data class AiChatSource(val threadId: Long, val subject: String)
internal data class AiChatStep(val label: String, val detail: String)

private val IDEAS = listOf(
    "What is waiting for my reply?",
    "Summarize what came in this week",
    "What do I have on my calendar and task list today?",
    "Any bills or receipts I should look at?",
)

/**
 * The chat's state. It is held by the mail/ai back-stack entry, so it survives opening a source and
 * coming back, and it goes when the screen is left. Nothing is written to disk.
 */
internal class AiChatModel : ViewModel() {
    val turns = mutableStateListOf<AiChatTurn>()
    var draft by mutableStateOf("")
    var busy by mutableStateOf(false)
}

/**
 * Ask questions about your mail, calendar and tasks (POST /mail/ai/chat). The whole conversation is sent
 * each time. The answer comes back with what the assistant looked up (a collapsible "thought" row) and
 * the threads it drew on; tapping one opens that conversation.
 */
@Composable
fun AiChatScreen(ws: Workspace, nav: Nav) {
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val model: AiChatModel = viewModel(key = "ai-chat") { AiChatModel() }
    val listState = rememberLazyListState()

    fun send(given: String? = null) {
        val text = (given ?: model.draft).trim()
        if (text.isEmpty() || model.busy) return
        if (given == null) model.draft = ""
        model.turns.add(AiChatTurn("user", text))
        model.busy = true
        scope.launch {
            try {
                val body = jsonOf("messages" to model.turns.map { mapOf("role" to it.role, "content" to it.text) })
                val res = ws.kern.api.post<JsonObject>("/mail/ai/chat", body)
                model.turns.add(AiChatTurn(
                    "assistant",
                    res.str("reply")?.takeIf { it.isNotBlank() } ?: "I couldn't find an answer.",
                    local = (res["local"] as? JsonPrimitive)?.booleanOrNull,
                    sources = aiSources(res["sources"]),
                    thinking = res.str("thinking").orEmpty(),
                    steps = aiSteps(res["steps"]),
                    seconds = (res["seconds"] as? JsonPrimitive)?.doubleOrNull,
                ))
            } catch (e: CancellationException) {
                // The screen was left while the question was out: it goes back in the field, then the cancel goes on.
                takeBack(model, text)
                throw e
            } catch (e: Exception) {
                takeBack(model, text)
                snack.show(aiError(e))
            } finally {
                model.busy = false
            }
        }
    }

    LaunchedEffect(model.turns.size, model.busy) {
        val last = model.turns.size + (if (model.busy) 1 else 0) - 1
        if (last >= 0) listState.animateScrollToItem(last)
    }

    val k = kern
    val canSend = model.draft.isNotBlank() && !model.busy
    Column(Modifier.fillMaxSize().background(k.bg).statusBarsPadding().navigationBarsPadding().imePadding()) {
        KTopBar("Ask mail", onBack = { nav.back() }, subtitle = "Private · nothing is saved") {
            if (model.turns.isNotEmpty() && !model.busy) {
                IconButton(onClick = { model.turns.clear() }) { Icon(Icons.Outlined.Delete, "New chat", tint = k.text2) }
            }
        }

        if (model.turns.isEmpty() && !model.busy) {
            AiWelcome(Modifier.weight(1f)) { send(it) }
        } else {
            LazyColumn(
                Modifier.weight(1f).fillMaxWidth(),
                state = listState,
                contentPadding = PaddingValues(horizontal = 14.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(18.dp),
            ) {
                items(model.turns) { AiBubble(it, nav) }
                if (model.busy) item { AiWorking() }
            }
        }

        // One rounded box that grows with what is typed (up to six lines), with the send button inside it.
        OutlinedTextField(
            value = model.draft,
            onValueChange = { model.draft = it },
            placeholder = { Text("Ask about your mail, calendar or tasks", color = k.text3) },
            minLines = 1,
            maxLines = 6,
            shape = RoundedCornerShape(26.dp),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Default),
            keyboardActions = KeyboardActions(),
            trailingIcon = {
                IconButton(
                    onClick = { send() }, enabled = canSend,
                    modifier = Modifier.padding(end = 4.dp).size(36.dp).clip(CircleShape).background(if (canSend) k.accent else k.surface2),
                ) { Icon(Icons.AutoMirrored.Outlined.Send, "Send", tint = if (canSend) k.onAccent else k.text3, modifier = Modifier.size(18.dp)) }
            },
            colors = OutlinedTextFieldDefaults.colors(
                focusedBorderColor = k.accent, unfocusedBorderColor = k.borderStrong, cursorColor = k.accent,
                focusedContainerColor = k.surface, unfocusedContainerColor = k.surface,
            ),
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AiWelcome(modifier: Modifier, onPick: (String) -> Unit) {
    val k = kern
    Column(modifier.fillMaxWidth().padding(28.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Box(Modifier.size(56.dp).clip(RoundedCornerShape(16.dp)).background(k.surface).border(1.dp, k.borderStrong, RoundedCornerShape(16.dp)), contentAlignment = Alignment.Center) {
            Sparkle(28.dp)
        }
        Spacer(Modifier.height(14.dp))
        Text("What do you want to know?", style = MaterialTheme.typography.titleLarge, color = k.text, textAlign = TextAlign.Center)
        Spacer(Modifier.height(6.dp))
        Text("I can search your mail, read conversations, and check your calendar and tasks.",
            style = MaterialTheme.typography.bodyMedium, color = k.text2, textAlign = TextAlign.Center)
        Spacer(Modifier.height(18.dp))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            IDEAS.forEach { idea ->
                Text(idea, style = MaterialTheme.typography.bodyMedium, color = k.text2,
                    modifier = Modifier.clip(RoundedCornerShape(18.dp)).background(k.surface).border(1.dp, k.borderStrong, RoundedCornerShape(18.dp))
                        .clickable { onPick(idea) }.padding(horizontal = 14.dp, vertical = 9.dp))
            }
        }
    }
}

@Composable
private fun AiWorking() {
    val k = kern
    val spin = rememberInfiniteTransition(label = "spin").animateFloat(0f, 360f, infiniteRepeatable(tween(1600, easing = LinearEasing), RepeatMode.Restart), label = "angle")
    Row(verticalAlignment = Alignment.CenterVertically) {
        AiAvatar(Modifier.rotate(spin.value))
        Spacer(Modifier.size(10.dp))
        Text("Searching your mail and thinking…", style = MaterialTheme.typography.bodyMedium, color = k.text3)
    }
}

@Composable
private fun AiAvatar(modifier: Modifier = Modifier) {
    val k = kern
    Box(modifier.size(28.dp).clip(RoundedCornerShape(8.dp)).background(k.surface).border(1.dp, k.borderStrong, RoundedCornerShape(8.dp)), contentAlignment = Alignment.Center) {
        Sparkle(15.dp)
    }
}

/** A question that wasn't answered goes back into the field, so it can be sent again. */
private fun takeBack(m: AiChatModel, text: String) {
    m.turns.removeLastOrNull()
    m.draft = if (m.draft.isBlank()) text else "$text\n${m.draft}"
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AiBubble(t: AiChatTurn, nav: Nav) {
    val k = kern
    if (t.role == "user") {
        Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.End) {
            Text(t.text, style = MaterialTheme.typography.bodyLarge, color = k.text,
                modifier = Modifier.widthIn(max = 320.dp).clip(RoundedCornerShape(18.dp, 18.dp, 4.dp, 18.dp)).background(k.surface2).padding(horizontal = 14.dp, vertical = 10.dp))
        }
        return
    }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
        AiAvatar(Modifier.padding(top = 2.dp))
        Spacer(Modifier.size(10.dp))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (t.thinking.isNotBlank() || t.steps.isNotEmpty()) AiThought(t)
            MarkdownText(t.text)
            if (t.sources.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                t.sources.forEach { s ->
                    Text(
                        s.subject.ifBlank { "(no subject)" }, style = MaterialTheme.typography.labelMedium, color = k.text2,
                        maxLines = 1, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.widthIn(max = 240.dp).clip(RoundedCornerShape(14.dp)).border(1.dp, k.borderStrong, RoundedCornerShape(14.dp))
                            .clickable { nav.go("mail/thread/${s.threadId}") }.padding(horizontal = 10.dp, vertical = 5.dp),
                    )
                }
            }
            t.local?.let { local ->
                Text(if (local) "LOCAL MODEL" else "HOSTED MODEL", style = MaterialTheme.typography.labelSmall, color = if (local) k.green else k.text3)
            }
        }
    }
}

/** "Thought for 12s · 3 steps", collapsed until tapped; opens to what was looked up and what the model reasoned. */
@Composable
private fun AiThought(t: AiChatTurn) {
    val k = kern
    var open by remember { mutableStateOf(false) }
    val secs = t.seconds?.takeIf { it >= 1 }?.let { "Thought for ${Math.round(it)}s" } ?: "Thinking"
    val title = if (t.steps.isEmpty()) secs else "$secs · ${t.steps.size} step${if (t.steps.size == 1) "" else "s"}"
    Column {
        Row(Modifier.clip(RoundedCornerShape(6.dp)).clickable { open = !open }.padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(title, style = MaterialTheme.typography.bodySmall, color = k.text3)
            Icon(Icons.Outlined.ExpandMore, if (open) "Hide" else "Show", tint = k.text3, modifier = Modifier.size(18.dp).rotate(if (open) 180f else 0f))
        }
        AnimatedVisibility(open) {
            Column(
                Modifier.padding(top = 6.dp, start = 4.dp).fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Row(Modifier.height(androidx.compose.foundation.layout.IntrinsicSize.Min)) {
                    Box(Modifier.width(2.dp).fillMaxHeight().background(k.borderStrong))
                    Column(Modifier.padding(start = 10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        t.steps.forEach { s ->
                            Text(
                                if (s.detail.isBlank()) "• ${s.label}" else "• ${s.label} · ${s.detail}",
                                style = MaterialTheme.typography.bodySmall, color = k.text2,
                            )
                        }
                        if (t.thinking.isNotBlank()) Text(t.thinking.trim(), style = MaterialTheme.typography.bodySmall, color = k.text3)
                    }
                }
            }
        }
    }
}

private fun aiSources(el: JsonElement?): List<AiChatSource> =
    (el as? JsonArray)?.mapNotNull { s ->
        val id = s.str("thread_id")?.toLongOrNull() ?: return@mapNotNull null
        AiChatSource(id, s.str("subject").orEmpty())
    }.orEmpty()

private fun aiSteps(el: JsonElement?): List<AiChatStep> =
    (el as? JsonArray)?.mapNotNull { s ->
        val label = s.str("label")?.takeIf { it.isNotBlank() } ?: return@mapNotNull null
        AiChatStep(label, s.str("detail").orEmpty())
    }.orEmpty()

private fun aiError(e: Exception): String = when {
    e is ApiError && e.status == 409 -> "The private model is busy with another question. Try again in a moment."
    e is ApiError && e.status == 404 -> "Your Kern server doesn't have the mail assistant yet. Update it, then try again."
    else -> e.message ?: "Something went wrong."
}
