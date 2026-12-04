package app.kern.ui

import app.kern.ui.screens.SwipeAxis
import app.kern.ui.screens.swipeAxis
import app.kern.ui.screens.swipeFires
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SwipeGestureTest {
    private val slop = 8f

    @Test fun aThumbArcIsAScroll() {
        assertEquals(SwipeAxis.SCROLL, swipeAxis(15f, 40f, slop))
        assertEquals(SwipeAxis.SCROLL, swipeAxis(-12f, -10f, slop))
    }

    @Test fun aSmallSidewaysWobbleDecidesNothing() = assertEquals(SwipeAxis.UNDECIDED, swipeAxis(12f, 2f, slop))

    @Test fun aClearSidewaysDragIsASwipe() {
        assertEquals(SwipeAxis.SWIPE, swipeAxis(20f, 5f, slop))
        assertEquals(SwipeAxis.SWIPE, swipeAxis(-30f, 12f, slop))
    }

    @Test fun aShortFlickRunsNothing() = assertFalse(swipeFires(40f, 3000f, 120f, 1000f))

    @Test fun farEnoughOrAHardLongFlickRuns() {
        assertTrue(swipeFires(-130f, 0f, 120f, 1000f))
        assertTrue(swipeFires(80f, 1500f, 120f, 1000f))
        assertFalse(swipeFires(80f, -1500f, 120f, 1000f))
        assertFalse(swipeFires(80f, 600f, 120f, 1000f))
    }
}
