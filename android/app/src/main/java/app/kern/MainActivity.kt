package app.kern

import android.content.Intent
import android.content.res.Configuration
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import app.kern.ui.KernRoot
import app.kern.ui.MailRoot
import app.kern.ui.Workspace
import app.kern.ui.theme.KernTheme
import kotlinx.coroutines.flow.MutableStateFlow

/** What the app was opened for: a route (from a widget, shortcut or notification) or shared text. */
sealed interface Launch {
    data class Route(val route: String) : Launch
    data class Share(val text: String, val subject: String?) : Launch
}

class MainActivity : ComponentActivity() {
    private val ws: Workspace by viewModels()
    private val launch = MutableStateFlow<Launch?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        edgeToEdge()
        if (savedInstanceState == null) handle(intent)
        setContent {
            val theme by app.settings.theme.collectAsState()
            // The bar icons follow the app's theme, which can differ from the phone's (Settings → Theme).
            val systemDark = androidx.compose.foundation.isSystemInDarkTheme()
            val dark = when (theme) { "dark" -> true; "light" -> false; else -> systemDark }
            androidx.compose.runtime.LaunchedEffect(dark) { this@MainActivity.dark = dark; edgeToEdge() }
            KernTheme(theme) {
                if (BuildConfig.MAIL_APP) MailRoot(ws, launch) else KernRoot(ws, launch)
            }
        }
    }

    /** Whether the app is showing dark; null until the theme is known (then the system's choice). */
    private var dark: Boolean? = null

    /** The system bars' icons follow the app's light/dark; read again when the system theme changes in place (configChanges uiMode). */
    private fun edgeToEdge() {
        val t = android.graphics.Color.TRANSPARENT
        // "auto" keeps Android's own scrim behind three-button navigation; only which icons it picks is ours.
        val style = SystemBarStyle.auto(t, t) { res ->
            dark ?: ((res.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES)
        }
        enableEdgeToEdge(statusBarStyle = style, navigationBarStyle = style)
    }

    // Rotation, dark mode, font size and similar are handled in place (android:configChanges), so a
    // half-written reply or page survives them; Compose recomposes with the new configuration.
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        edgeToEdge()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    private fun handle(intent: Intent?) {
        intent ?: return
        // Any app can start this activity: a malformed extras bundle must not crash it.
        launch.value = runCatching { when {
            intent.action == Intent.ACTION_SEND -> intent.getStringExtra(Intent.EXTRA_TEXT)?.let {
                Launch.Share(it, intent.getStringExtra(Intent.EXTRA_SUBJECT))
            }
            intent.getStringExtra(EXTRA_ROUTE) != null -> Launch.Route(intent.getStringExtra(EXTRA_ROUTE)!!)
            intent.action == "app.kern.NEW_PAGE" -> Launch.Route("new-page")
            intent.action == "app.kern.NEW_TASK" -> Launch.Route("new-task")
            intent.action == "app.kern.REVIEW" -> Launch.Route("review")
            intent.action == "app.kern.SEARCH" -> Launch.Route("search")
            else -> launch.value
        } }.getOrElse { launch.value }
    }

    companion object {
        const val EXTRA_ROUTE = "route"
    }
}
