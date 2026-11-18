package com.example.capme.connect

import androidx.activity.ComponentActivity
import androidx.activity.enableEdgeToEdge
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Task 37.1: the connect screen under the same edge-to-edge window setup as MainActivity. Nothing here
 * contacts a backend; the fetcher always fails. The keyboard is not raised: `adb shell input` is refused on
 * the test phone, so the keyboard-up layout is checked by screenshot, not here.
 */
@RunWith(AndroidJUnit4::class)
class ConnectScreenTest {
    @get:Rule
    val rule = createAndroidComposeRule<ComponentActivity>()

    private val offline = StatusFetcher { _, _ -> throw java.io.IOException("offline") }

    private fun show(initial: Connection?, defaultAddress: String) {
        rule.activityRule.scenario.onActivity { it.enableEdgeToEdge() }
        rule.setContent { ConnectScreen(initial = initial, fetcher = offline, onConnected = {}, defaultAddress = defaultAddress) }
    }

    private fun statusBarTop(): Int {
        var top = 0
        rule.activityRule.scenario.onActivity {
            val insets = ViewCompat.getRootWindowInsets(it.window.decorView)
            top = insets?.getInsets(WindowInsetsCompat.Type.systemBars())?.top ?: 0
        }
        return top
    }

    @Test
    fun titleHelpAndConnectAreShownAndTitleIsBelowTheStatusBar() {
        show(initial = null, defaultAddress = "https://box.example:8443")
        rule.onNodeWithText("Connect to CAPME").assertIsDisplayed()
        rule.onNodeWithText("Connect").assertIsDisplayed()
        val titleTop = rule.onNodeWithText("Connect to CAPME").fetchSemanticsNode().boundsInWindow.top
        assertTrue("title ($titleTop) must start below the status bar (${statusBarTop()})", titleTop >= statusBarTop())
    }

    @Test
    fun firstRunWithDefaultAddressShowsTokenFieldAndKeepsAddressUnderAdvanced() {
        show(initial = null, defaultAddress = "https://box.example:8443")
        rule.onNodeWithText("Bearer token").performScrollTo().assertIsDisplayed()
        rule.onNodeWithText("Paste token").assertIsDisplayed()
        rule.onNodeWithText("Backend address (https://)").assertDoesNotExist()
        rule.onNodeWithText("Advanced settings").performClick()
        rule.onNodeWithText("Backend address (https://)").performScrollTo().assertIsDisplayed()
    }

    @Test
    fun connectIsDisabledWithoutATokenAndEnabledAfterTyping() {
        show(initial = null, defaultAddress = "https://box.example:8443")
        rule.onNodeWithText("Connect").assertIsNotEnabled()
        rule.onNodeWithText("Bearer token").performTextInput("abc")
        rule.onNodeWithText("Connect").assertIsEnabled()
    }

    @Test
    fun unreachableBackendShowsAPlainLanguageMessage() {
        show(initial = Connection("https://box.example:8443", "abc"), defaultAddress = "")
        rule.onNodeWithText("Connect").performClick()
        rule.waitUntil(5_000) {
            rule.onAllNodesWithText("Cannot reach the backend. Is the phone on the same network or Tailscale?")
                .fetchSemanticsNodes().isNotEmpty()
        }
    }

    @Test
    fun knownConnectionShowsOnlyConnectAndAdvanced() {
        show(initial = Connection("https://box.example:8443", "abc"), defaultAddress = "")
        rule.onNodeWithText("Connect").assertIsDisplayed()
        rule.onNodeWithText("Advanced settings").assertIsDisplayed()
        rule.onNodeWithText("Bearer token").assertDoesNotExist()
    }

    @Test
    fun settingsScreenShowsTitleAndButtons() {
        rule.activityRule.scenario.onActivity { it.enableEdgeToEdge() }
        rule.setContent { ConnectionSettingsScreen(Connection("https://box.example:8443", "abc"), onChange = {}, onDelete = {}) }
        rule.onNodeWithText("Connection").assertIsDisplayed()
        rule.onNodeWithText("Change connection").assertIsDisplayed()
        rule.onNodeWithText("Delete connection").assertIsDisplayed()
    }
}
