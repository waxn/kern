package app.kern.ui.screens

import app.kern.data.KernJson
import app.kern.data.MailAddr
import app.kern.data.MailContact
import app.kern.data.MailContactList
import app.kern.data.MailSender
import kotlinx.serialization.decodeFromString
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ContactsTest {
    @Test fun readsTheServersContactList() {
        val r = KernJson.decodeFromString<MailContactList>(
            """{"contacts":[{"id":3,"addr":"ada@example.org","name":"Ada","mailName":"Ada L","customName":"Ada","sent":2,"received":5,
               "firstSeen":"2026-01-02T03:04:05+00:00","lastSeen":null,"lastSent":"2026-02-03T04:05:06+00:00",
               "starred":true,"saved":true,"hidden":false,"automated":false,"photo":4}],
               "total":1,"counts":{"contacts":1,"other":7,"starred":1,"hidden":0}}""")
        val c = r.contacts.single()
        assertEquals("Ada", c.customName)
        assertEquals("Ada L", c.mailName)
        assertEquals("2026-02-03T04:05:06+00:00", c.lastSent)
        assertEquals(4, c.photo)
        assertEquals(7, r.counts.other)
    }

    @Test fun readsOneContactAndAnOlderServersSender() {
        val c = KernJson.decodeFromString<MailContact>(
            """{"id":3,"addr":"ada@example.org","photo":null,"notes":"met at the fair","photoSource":"email",
               "threads":[{"id":9,"subject":"Hello","lastDate":"2026-02-03T04:05:06+00:00"}]}""")
        assertNull(c.photo)
        assertEquals("met at the fair", c.notes)
        assertEquals("email", c.photoSource)
        assertEquals(9L, c.threads.single().id)
        assertNull(KernJson.decodeFromString<MailSender>("""{"addr":"ada@example.org","name":""}""").contactId)
    }

    @Test fun completesTheAddressBeingTyped() {
        assertEquals("" to "ad", lastRecipient("ad"))
        assertEquals("bo@x.org," to "ad", lastRecipient("bo@x.org, ad"))
        assertEquals("" to "\"Doe, Ja", lastRecipient("\"Doe, Ja"))
        assertEquals("Ada <ada@example.org>, ", completeRecipient("ad", MailAddr("Ada", "ada@example.org")))
        val line = completeRecipient("bo@x.org, ja", MailAddr("Doe, Jane", "jane@x.org"))
        assertEquals("bo@x.org, \"Doe, Jane\" <jane@x.org>, ", line)
        assertEquals(listOf("bo@x.org", "jane@x.org"), parseAddrs(line).map { it.addr })
    }
}
