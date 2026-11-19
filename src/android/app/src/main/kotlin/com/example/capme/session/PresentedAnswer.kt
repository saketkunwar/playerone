package com.example.capme.session

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.example.capme.projects.StatusPill
import com.example.capme.ui.Spacing
import com.example.capme.ui.StatusKind

/** How sure the engine is about one key point, in words a person understands. */
enum class Assurance(val label: String, val kind: StatusKind) {
    VERIFIED("Verified in the source", StatusKind.OK),
    INFERRED("Worked out from sources", StatusKind.ACTIVE),
    CONFLICT("Sources disagree", StatusKind.BAD),
    UNSURE("Not verified", StatusKind.WARN),
}

data class KeyPoint(val text: String, val assurance: Assurance)

data class MatrixView(val columns: List<String>, val rows: List<Pair<String, List<String>>>)

/** The parts of a released CSP the phone shows besides the headline. Pure, so it can be tested. */
data class PresentedAnswerModel(
    val headline: String,
    val points: List<KeyPoint>,
    val matrix: MatrixView?,
    val nextStep: String,
    val charts: List<BarChartData> = emptyList(),
) {
    val isEmpty: Boolean get() = headline.isBlank() && points.isEmpty() && matrix == null && charts.isEmpty()

    companion object {
        @Suppress("UNCHECKED_CAST")
        private fun maps(v: Any?): List<Map<String, Any?>> = (v as? List<Any?>).orEmpty().mapNotNull { it as? Map<String, Any?> }

        fun from(csp: Map<String, Any?>?): PresentedAnswerModel? {
            if (csp == null || csp["system_error"] != null) return null
            val spoken = csp["spoken_projection"] as? Map<*, *>
            val headline = (spoken?.get("bluf_headline") as? String).orEmpty().trim()
            val next = (spoken?.get("voice_options_prompt") as? String).orEmpty().trim()
            val points = maps(csp["audit_claims"]).mapNotNull { c ->
                val text = (c["statement"] as? String).orEmpty().trim()
                if (text.isEmpty()) return@mapNotNull null
                val cited = (c["cited_span_ids"] as? List<*>).orEmpty().isNotEmpty()
                val assurance = when (c["derivation"]) {
                    "CONFLICT_DETECTED" -> Assurance.CONFLICT
                    "DIRECT_EXTRACTION" -> if (cited) Assurance.VERIFIED else Assurance.UNSURE
                    "MULTI_HOP_INFERENCE" -> if (cited) Assurance.INFERRED else Assurance.UNSURE
                    else -> Assurance.UNSURE
                }
                KeyPoint(text, assurance)
            }.take(4)
            val matrix = (csp["comparative_matrix"] as? Map<String, Any?>)?.let { m ->
                val attrs = maps(m["attributes"]).sortedBy { (it["priority_rank"] as? Number)?.toInt() ?: 99 }
                val entities = maps(m["entities"])
                val cells = maps(m["cells"])
                if (attrs.isEmpty() || entities.isEmpty()) null else MatrixView(
                    columns = attrs.map { (it["label"] as? String).orEmpty() },
                    rows = entities.map { e ->
                        val label = (e["label"] as? String).orEmpty()
                        label to attrs.map { a ->
                            val cell = cells.firstOrNull { it["entity_id"] == e["entity_id"] && it["attribute_id"] == a["attribute_id"] }
                            when (val v = cell?.get("value")) {
                                null -> "-"
                                is Double -> if (v % 1.0 == 0.0) v.toLong().toString() else v.toString()
                                else -> v.toString()
                            }
                        }
                    },
                )
            }
            @Suppress("UNCHECKED_CAST")
            val charts = BarChartData.fromMatrix(csp["comparative_matrix"] as? Map<String, Any?>)
            val model = PresentedAnswerModel(headline, points, matrix, next, charts)
            return if (model.isEmpty) null else model
        }
    }
}

/** Key points and comparison of a released answer (CSP). The headline is drawn by the caller. */
@Composable
fun PresentedAnswer(model: PresentedAnswerModel, modifier: Modifier = Modifier) {
    Column(modifier, verticalArrangement = Arrangement.spacedBy(Spacing.gap)) {
        model.charts.forEach { BarChart(it) }
        if (model.points.isNotEmpty()) {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(Modifier.padding(Spacing.screen), verticalArrangement = Arrangement.spacedBy(Spacing.gap)) {
                    Text("Key points", style = MaterialTheme.typography.titleMedium)
                    model.points.forEachIndexed { i, p ->
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(p.text, style = MaterialTheme.typography.bodyLarge)
                            StatusPill(p.assurance.label, p.assurance.kind)
                        }
                        if (i < model.points.lastIndex) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    }
                }
            }
        }
        model.matrix?.let { m ->
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(
                    Modifier.padding(Spacing.screen).horizontalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(Spacing.small),
                ) {
                    Text("Comparison", style = MaterialTheme.typography.titleMedium)
                    Row(horizontalArrangement = Arrangement.spacedBy(Spacing.gap)) {
                        Text("", Modifier.width(120.dp))
                        m.columns.forEach { Text(it, Modifier.width(110.dp), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary) }
                    }
                    m.rows.forEach { (label, values) ->
                        Row(horizontalArrangement = Arrangement.spacedBy(Spacing.gap)) {
                            Text(label, Modifier.width(120.dp), style = MaterialTheme.typography.titleSmall)
                            values.forEach { Text(it, Modifier.width(110.dp), style = MaterialTheme.typography.bodyLarge) }
                        }
                    }
                }
            }
        }
        if (model.nextStep.isNotBlank()) {
            Text(model.nextStep, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
