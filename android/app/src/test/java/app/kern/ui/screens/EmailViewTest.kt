package app.kern.ui.screens

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class EmailViewTest {
    private fun bytes(vararg v: Int) = ByteArray(v.size) { v[it].toByte() }

    @Test fun sniffsRasterPictures() {
        assertEquals("image/png", sniffImage(bytes(0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A)))
        assertEquals("image/jpeg", sniffImage(bytes(0xFF, 0xD8, 0xFF, 0xE0)))
        assertEquals("image/gif", sniffImage("GIF89a".toByteArray()))
        assertEquals("image/webp", sniffImage("RIFF\u0000\u0000\u0000\u0000WEBPVP8".toByteArray()))
    }

    @Test fun neverSniffsSvgOrHtml() {
        assertNull(sniffImage("<svg xmlns=".toByteArray()))
        assertNull(sniffImage("<html>".toByteArray()))
        assertNull(sniffImage(ByteArray(0)))
    }

    @Test fun columnsOfTextAreAligned() {
        assertTrue(looksAligned("Item\tQty\nWidget\t2\n"))
        assertTrue(looksAligned("Name      Value\nfoo       1\n"))
        assertFalse(looksAligned("Hi Bob,\n\nSee you at noon.  Thanks!\n\nAlice"))
        assertFalse(looksAligned("\tindented once\nplain line"))
    }
}
