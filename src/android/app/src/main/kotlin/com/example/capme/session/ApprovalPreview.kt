package com.example.capme.session

import com.example.capme.ui.UiText

/**
 * What the glance view shows next to the Approve and Decline controls, so that a request is not approved blind
 * (Req 9.12, 9.13): the summary and the start of the real diff or command. The full diff is in Details.
 */
data class ApprovalPreview(
    val proposalId: String,
    val summary: String,
    /** The target path of a file write, or the name of the kind of action. */
    val title: String,
    val lines: List<String>,
    /** True if [lines] is only the start of the diff or command. */
    val truncated: Boolean,
    /** The approval CSP's gist, when the backend sent one. The glance view shows this instead of the raw lines. */
    val gist: ApprovalGist? = null,
) {
    /** The one line that says exactly what is asked: the file path, or the command or address. Shown, never spoken. */
    val detail: String
        get() = lines.firstOrNull { it.startsWith("command:") || it.startsWith("url:") } ?: title

    companion object {
        const val MAX_LINES = 8

        @Suppress("UNCHECKED_CAST")
        private fun maps(v: Any?): List<Map<String, Any?>> = (v as? List<Any?>).orEmpty().mapNotNull { it as? Map<String, Any?> }

        /** The preview of [proposalId] among [approvals] (the `pending_approvals` of the session), or null. */
        fun of(approvals: List<Map<String, Any?>>, proposalId: String?, gist: ApprovalGist? = null): ApprovalPreview? {
            val a = approvals.firstOrNull { it["proposal_id"] == proposalId && proposalId != null } ?: return null
            val summary = a["summary"] as? String ?: ""
            val file = maps(a["files"]).firstOrNull()
            val all: List<String>
            val title: String
            if (file != null) {
                title = file["path"] as? String ?: UiText.actionKind("FILE_WRITE")
                all = (file["diff"] as? String).orEmpty().split("\n").filter { it.isNotEmpty() }
            } else {
                title = UiText.actionKind(a["action_kind"] as? String ?: "")
                all = (a["lines"] as? List<*>).orEmpty().filterIsInstance<String>().filter { it.isNotEmpty() }
            }
            return ApprovalPreview(proposalId.orEmpty(), summary, title, all.take(MAX_LINES), all.size > MAX_LINES, gist)
        }
    }
}
