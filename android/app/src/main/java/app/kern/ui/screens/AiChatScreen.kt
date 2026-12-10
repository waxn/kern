package app.kern.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Send
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewmodel.compose.viewModel
import app.kern.data.ApiError
import app.kern.data.jsonOf
import app.kern.data.str
import app.kern.ui.Nav
import app.kern.ui.Workspace
import app.kern.ui.components.KField
import app.kern.ui.components.KTopBar
import app.kern.ui.components.LocalSnack
import app.kern.ui.components.Pill
import app.kern.ui.theme.kern
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull

/** One message in the chat. */
internal class AiChatTurn(
    val role: String,
    val text: String,
    /** Assistant replies only: true when a model on the user's own server answered. */
    val local: Boolean? = null,
    val sources: List<AiChatSource> = emptyList(),
)

internal data class AiChatSource(val threadId: Long, val subject: String)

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
 * Ask questions about your mail (POST /mail/ai/chat). The whole conversation is sent each time, and
 * the answer comes back with the threads it drew on; tapping one opens that conversation.
 */
@Composable
fun AiChatScreen(ws: Workspace, nav: Nav) {
    val scope = rememberCoroutineScope()
    val snack = LocalSnack.current
    val model: AiChatModel = viewModel(key = "ai-chat") { AiChatModel() }
    val listState = rememberLazyListState()

    fun send() {
        val text = model.draft.trim()
        if (text.isEmpty() || model.busy) return
        model.draft = ""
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

    val canSend = model.draft.isNotBlank() && !model.busy
    Column(Modifier.fillMaxSize().background(kern.bg).statusBarsPadding().navigationBarsPadding().imePadding()) {
        KTopBar("Ask Kern", onBack = { nav.back() }, subtitle = "About your mail") {
            if (model.turns.isNotEmpty() && !model.busy) {
                IconButton(onClick = { model.turns.clear() }) { Icon(Icons.Outlined.Delete, "Clear conversation", tint = kern.text2) }
            }
        }

        if (model.turns.isEmpty() && !model.busy) {
            Column(Modifier.weight(1f).fillMaxWidth().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
                Text("Ask about your mail", style = MaterialTheme.typography.titleMedium, color = kern.text)
                Spacer(Modifier.size(6.dp))
                Text("For example: what did the landlord say about the lease? Nothing is saved. The conversation clears when you go back from this screen.",
                    style = MaterialTheme.typography.bodyMedium, color = kern.text2)
            }
        } else {
            LazyColumn(
                Modifier.weight(1f).fillMaxWidth(),
                state = listState,
                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                items(model.turns) { AiBubble(it, nav) }
                if (model.busy) item {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = kern.accent)
                        Spacer(Modifier.size(8.dp))
                        Text("Thinking…", style = MaterialTheme.typography.bodyMedium, color = kern.text3)
                    }
                }
            }
        }

        Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.Bottom) {
            KField(
                model.draft, { model.draft = it }, "Ask about your mail", Modifier.weight(1f),
                singleLine = false,
                keyboard = KeyboardOptions(imeAction = ImeAction.Send),
                actions = KeyboardActions(onSend = { send() }),
            )
            IconButton(onClick = { send() }, enabled = canSend) {
                Icon(Icons.AutoMirrored.Outlined.Send, "Send", tint = if (canSend) kern.accent else kern.text3)
            }
        }
    }
}

/** A question that wasn't answered goes back into the field, so it can be sent again. */
private fun takeBack(m: AiChatModel, text: String) {
    m.turns.removeLastOrNull()
    m.draft = if (m.draft.isBlank()) text else "$text\n${m.draft}"
}

@Composable
private fun AiBubble(t: AiChatTurn, nav: Nav) {
    val k = kern
    val mine = t.role == "user"
    Column(Modifier.fillMaxWidth(), horizontalAlignment = if (mine) Alignment.End else Alignment.Start) {
        Box(
            Modifier.widthIn(max = 320.dp).bubble(if (mine) k.accent else k.surface, if (mine) null else k.border)
                .padding(horizontal = 12.dp, vertical = 9.dp)
        ) {
            Text(t.text, style = MaterialTheme.typography.bodyMedium, color = if (mine) k.onAccent else k.text)
        }
        if (!mine) {
            t.local?.let { local ->
                Spacer(Modifier.size(4.dp))
                Pill(if (local) "Local model" else "Hosted model", if (local) k.accent else k.text2)
            }
            t.sources.forEach { s ->
                Text(
                    "Source: ${s.subject.ifBlank { "(no subject)" }}",
                    style = MaterialTheme.typography.labelMedium,
                    color = k.accent,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.widthIn(max = 320.dp).clickable { nav.go("mail/thread/${s.threadId}") }.padding(vertical = 4.dp),
                )
            }
        }
    }
}

/** Fill and optional outline for a chat bubble. */
private fun Modifier.bubble(fill: Color, outline: Color?): Modifier {
    val shape = RoundedCornerShape(14.dp)
    val filled = background(fill, shape)
    return if (outline != null) filled.border(1.dp, outline, shape) else filled
}

private fun aiSources(el: JsonElement?): List<AiChatSource> =
    (el as? JsonArray)?.mapNotNull { s ->
        val id = s.str("thread_id")?.toLongOrNull() ?: return@mapNotNull null
        AiChatSource(id, s.str("subject").orEmpty())
    }.orEmpty()

private fun aiError(e: Exception): String = when {
    e is ApiError && e.status == 409 -> "The private model is busy with another question. Try again in a moment."
    e is ApiError && e.status == 404 -> "Your Kern server doesn't have the mail assistant yet. Update it, then try again."
    else -> e.message ?: "Something went wrong."
}
