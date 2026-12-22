package app.kern.ui.components

import androidx.compose.animation.core.animate
import androidx.compose.animation.core.spring
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.unit.Velocity

/**
 * A header that floats over a list and slides away with it, coming back as soon as you scroll up (Gmail's
 * search bar). The list scrolls as usual and the header follows what the list actually moved, so the two
 * never drift apart: near the top the header is simply part of the list; further down it slides out and
 * back in by exactly as much as the list scrolls. Let go with it halfway and it settles open or shut.
 *
 * Only the header's [offset] changes while scrolling (draw it with `graphicsLayer { translationY = offset }`),
 * so nothing is measured again on each frame. Give the list a top padding of [height] and put [this] on a
 * parent of the list with `Modifier.nestedScroll`.
 */
class CollapsingHeader : NestedScrollConnection {
    /** How far the header has slid up: 0 is fully shown, -[height] fully hidden. */
    var offset by mutableFloatStateOf(0f)
        private set

    /** The header's height in pixels (from `onSizeChanged`). */
    var height by mutableIntStateOf(0)

    /** While true (searching, say) the header stays fully shown. */
    var locked: () -> Boolean = { false }

    /** How far the list is from its top in pixels (Int.MAX_VALUE once past its first row). */
    var scrolled: () -> Int = { Int.MAX_VALUE }

    fun show() { offset = 0f }

    private fun place(to: Float) {
        // Never hidden further than the list has moved: at the top the header is the list's first row.
        offset = to.coerceIn(-height.toFloat(), 0f).coerceAtLeast(-scrolled().toFloat())
    }

    override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset {
        if (locked()) offset = 0f else place(offset + consumed.y)
        return Offset.Zero
    }

    override suspend fun onPostFling(consumed: Velocity, available: Velocity): Velocity {
        val h = height.toFloat()
        if (locked() || offset >= 0f || offset <= -h || scrolled() < h) return Velocity.Zero
        val target = if (offset > -h / 2) 0f else -h
        animate(offset, target, animationSpec = spring(stiffness = 700f)) { v, _ -> place(v) }
        return Velocity.Zero
    }
}
