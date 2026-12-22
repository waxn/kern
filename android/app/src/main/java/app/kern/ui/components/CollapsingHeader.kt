package app.kern.ui.components

import androidx.compose.animation.core.animate
import androidx.compose.animation.core.spring
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.layout.layout
import androidx.compose.ui.unit.Velocity

/**
 * A header that scrolls away with the list under it and comes back as soon as you scroll back up (like
 * Gmail's search bar). It moves exactly as far as the list would have, so what's under your finger stays
 * under it: scrolling down, the header takes the movement first until it's gone; scrolling up, it comes
 * back first. Let go halfway and it settles open or shut.
 *
 * Give the header's pieces, top to bottom, [piece] (index 0, 1, …) and put [this] on a parent of the list
 * with `Modifier.nestedScroll`. The pieces are laid out shorter instead of moved over the list, so
 * nothing is hidden under them.
 */
class CollapsingHeader : NestedScrollConnection {
    /** How far the header has scrolled away: 0 is fully shown, -[total] fully hidden. */
    var offset by mutableFloatStateOf(0f)
        private set
    private val heights = IntArray(4)
    private val total: Float get() = heights.sum().toFloat()

    /** While true (searching, say) the header stays fully shown. */
    var locked: () -> Boolean = { false }

    fun show() { offset = 0f }

    private fun take(dy: Float): Float {
        if (locked()) { offset = 0f; return 0f }
        val next = (offset + dy).coerceIn(-total, 0f)
        val used = next - offset
        offset = next
        return used
    }

    override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset =
        Offset(0f, take(available.y))

    override suspend fun onPostFling(consumed: Velocity, available: Velocity): Velocity {
        val t = total
        if (offset < 0f && offset > -t) {
            val target = if (offset > -t / 2) 0f else -t
            animate(offset, target, animationSpec = spring(stiffness = 600f)) { v, _ -> offset = v }
        }
        return Velocity.Zero
    }

    /** One piece of the header: shown less from the top as the header scrolls away. */
    fun piece(index: Int): Modifier = Modifier.clipToBounds().layout { measurable, constraints ->
        val p = measurable.measure(constraints)
        heights[index] = p.height
        val above = (0 until index).sumOf { heights[it] }
        val hidden = (-offset - above).coerceIn(0f, p.height.toFloat()).toInt()
        layout(p.width, p.height - hidden) { p.place(0, -hidden) }
    }

    /** A piece that is no longer on screen (the folder bar while mail is loading, say). */
    fun gone(index: Int) {
        heights[index] = 0
        offset = offset.coerceAtLeast(-total)
    }
}
