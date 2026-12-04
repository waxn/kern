package app.kern.ui.screens

import kotlin.math.abs
import kotlin.math.sign

/** Which way a touch on a list row is going. */
internal enum class SwipeAxis { UNDECIDED, SCROLL, SWIPE }

/**
 * Reads the finger's travel since it landed ([x], [y], in px). A swipe has to go well past the
 * touch [slop] and be clearly sideways; a thumb scrolling in an arc is a scroll.
 */
internal fun swipeAxis(x: Float, y: Float, slop: Float): SwipeAxis = when {
    abs(y) > slop && abs(x) <= 2 * abs(y) -> SwipeAxis.SCROLL
    abs(x) > 2 * slop && abs(x) > 2 * abs(y) -> SwipeAxis.SWIPE
    else -> SwipeAxis.UNDECIDED
}

/** Whether letting go runs the action: past the line, or a hard flick that got most of the way. */
internal fun swipeFires(dx: Float, velocity: Float, threshold: Float, fling: Float): Boolean =
    abs(dx) > threshold || (abs(velocity) > fling && sign(velocity) == sign(dx) && abs(dx) > threshold * 0.6f)
