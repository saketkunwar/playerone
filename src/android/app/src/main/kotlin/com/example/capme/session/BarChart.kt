package com.example.capme.session

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.example.capme.ui.Spacing

data class Bar(val label: String, val value: Double, val text: String, val anomalous: Boolean)

/** One numeric attribute of the comparison, drawn as one bar per entity. */
data class BarChartData(val title: String, val unit: String?, val bars: List<Bar>) {
    val max: Double get() = bars.maxOf { it.value }

    /** Bar length as a share of the chart width, 0 to 1. */
    fun fraction(bar: Bar): Float = if (max <= 0.0) 0f else (bar.value / max).toFloat().coerceIn(0f, 1f)

    /** The chart read aloud by TalkBack: title, then each entity with its value. */
    val description: String
        get() = title + (unit?.let { " ($it)" } ?: "") + ": " + bars.joinToString(", ") { "${it.label} ${it.text}" }

    companion object {
        const val MAX_CHARTS = 2
        const val MAX_BARS = 6

        @Suppress("UNCHECKED_CAST")
        private fun maps(v: Any?): List<Map<String, Any?>> = (v as? List<Any?>).orEmpty().mapNotNull { it as? Map<String, Any?> }

        fun format(v: Double): String = if (v % 1.0 == 0.0 && kotlin.math.abs(v) < 1e15) v.toLong().toString() else java.lang.String.format(java.util.Locale.US, "%.2f", v).trimEnd('0').trimEnd('.')

        /**
         * Charts for the most important numeric attributes of a comparison matrix (raw CSP map). An attribute is
         * charted when at least two entities have a value, every value is a non-negative number, and not all are zero.
         */
        fun fromMatrix(matrix: Map<String, Any?>?): List<BarChartData> {
            if (matrix == null) return emptyList()
            val attrs = maps(matrix["attributes"]).sortedBy { (it["priority_rank"] as? Number)?.toInt() ?: 99 }
            val entities = maps(matrix["entities"])
            val cells = maps(matrix["cells"])
            return attrs.mapNotNull { a ->
                val bars = entities.mapNotNull { e ->
                    val cell = cells.firstOrNull { it["entity_id"] == e["entity_id"] && it["attribute_id"] == a["attribute_id"] }
                    val n = (cell?.get("value") as? Number)?.toDouble()?.takeIf { it.isFinite() } ?: return@mapNotNull null
                    Bar((e["label"] as? String).orEmpty(), n, format(n), e["is_anomalous"] == true)
                }
                if (bars.size < 2 || bars.any { it.value < 0 } || bars.all { it.value == 0.0 }) return@mapNotNull null
                BarChartData((a["label"] as? String).orEmpty(), (a["unit"] as? String)?.takeIf { it.isNotBlank() }, bars.take(MAX_BARS))
            }.take(MAX_CHARTS)
        }
    }
}

/** Horizontal bars, one per entity. An anomalous entity is drawn in the error colour and marked in words. */
@Composable
fun BarChart(data: BarChartData, modifier: Modifier = Modifier) {
    Card(modifier, colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
        Column(
            Modifier.padding(Spacing.screen).semantics(mergeDescendants = true) { contentDescription = data.description },
            verticalArrangement = Arrangement.spacedBy(Spacing.small),
        ) {
            Text(data.title + (data.unit?.let { " ($it)" } ?: ""), style = MaterialTheme.typography.titleMedium)
            data.bars.forEach { bar ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Spacing.small)) {
                    Text(bar.label, Modifier.width(96.dp), style = MaterialTheme.typography.labelLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Box(Modifier.weight(1f).height(22.dp).clip(RoundedCornerShape(4.dp)).background(MaterialTheme.colorScheme.surfaceVariant)) {
                        Box(
                            Modifier.fillMaxHeight().fillMaxWidth(data.fraction(bar).coerceAtLeast(0.02f))
                                .background(if (bar.anomalous) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary),
                        )
                    }
                    Text(bar.text + if (bar.anomalous) " !" else "", Modifier.width(64.dp), style = MaterialTheme.typography.labelLarge)
                }
            }
        }
    }
}
