package app.kern.data

import org.junit.Assert.assertEquals
import org.junit.Test

/** Each request goes to the address that answers it when a server keeps home, notes and mail apart. */
class AddressesTest {
    @Test fun mailGoesToTheMailAddress() {
        assertEquals("mail", Api.partFor("/api/mail/threads"))
        assertEquals("mail", Api.partFor("/api/mail/messages/4/attachments/2"))
    }

    @Test fun signingInAndTheSiteGoToHome() {
        for (p in listOf("/api/auth/login", "/api/auth/logout", "/api/site", "/api/health", "/api/setup", "/api/home/today"))
            assertEquals(p, "home", Api.partFor(p))
    }

    @Test fun everythingElseGoesToNotes() {
        for (p in listOf("/api/notes/", "/api/tasks/3", "/api/files", "/api/web/1/snapshot", "/media/a.png", "/git/x.git",
                         "/api/settings", "/api/sitemap", "/api/mailbox"))
            assertEquals(p, "notes", Api.partFor(p))
    }
}
