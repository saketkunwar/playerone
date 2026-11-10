package com.example.capme.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.capme.compiler.ComponentSpec
import com.example.capme.compiler.RenderPlan
import com.example.capme.pruner.PrunedGraph
import com.example.capme.viewport.Viewport
import kotlin.math.roundToInt

/** Callbacks from the mobile cells to the session layer. */
class RenderCellActions(
    val onApprove: () -> Unit,
    val onPinForDesk: () -> Unit,
    val onSource: () -> Unit = {},
)

fun statusComposeColour(name: String?): Color = when (name) {
    "green" -> Color(0xFF2E7D32)
    "amber" -> Color(0xFFF9A825)
    "red" -> Color(0xFFC62828)
    else -> Color(0xFF757575)
}

private fun ComponentSpec.str(k: String): String? = props[k] as? String

/** Entry point: picks the composable for the plan's Render_Cell. Viewport is in dp. */
@Composable
fun RenderCellHost(plan: RenderPlan, vp: Viewport, pulse: PulseState, actions: RenderCellActions, modifier: Modifier = Modifier) {
    when (plan.cell) {
        "GLANCEABLE_MOBILE" -> GlanceableMobile(plan, vp, pulse, actions, modifier)
        "DEEP_AUDIT_MOBILE" -> DeepAuditMobile(plan, vp, actions, modifier)
        "KINETIC_MOBILE" -> KineticScreen(plan, modifier)
        else -> Box(modifier)
    }
}

@Composable
fun GlanceableMobile(plan: RenderPlan, vp: Viewport, pulse: PulseState, actions: RenderCellActions, modifier: Modifier = Modifier) {
    val dock = plan.components.firstOrNull { it.kind == "ThumbDock" }
    Box(modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize().offset { IntOffset(0, 0) }) {
            for (c in plan.components) {
                when (c.kind) {
                    "BannerPill" -> BannerPill(c.str("label") ?: "", c.str("colour"))
                    "SubtitleBar" -> SubtitleBar(c.str("text") ?: "")
                    "PrunedStackTD" -> PrunedStackTD(c.props["graph"] as? PrunedGraph, c.props["nodeColours"], pulse.pulsingNodeId)
                    "HeroKpiCard" -> HeroKpiCard(c)
                    "SourceCountBadge" -> Text(c.str("text") ?: "", Modifier.padding(8.dp).clickable { actions.onSource() }, fontSize = 14.sp)
                }
            }
        }
        if (dock != null) ThumbDock(dock, vp, actions)
    }
}

@Composable
fun BannerPill(label: String, colour: String?) {
    Box(
        Modifier.fillMaxWidth().background(statusComposeColour(colour), RoundedCornerShape(50)).padding(vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) { Text(label, color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold) }
}

@Composable
fun SubtitleBar(text: String) {
    Text(text, Modifier.fillMaxWidth().background(Color(0xCC000000)).padding(8.dp), color = Color.White, fontSize = 16.sp)
}

/** Top-down micro-stack at 100% portrait width, no pan or zoom (Req 6.6). The primary node pulses while [pulsingId] is set. */
@Composable
fun PrunedStackTD(graph: PrunedGraph?, nodeColours: Any?, pulsingId: String?) {
    if (graph == null) return
    @Suppress("UNCHECKED_CAST")
    val colours = nodeColours as? Map<String, String> ?: emptyMap()
    Column(Modifier.fillMaxWidth().padding(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        for (n in graph.nodes) {
            PulsingNode(n.label ?: n.id, statusComposeColour(colours[n.id]), n.id == pulsingId)
            graph.edges.firstOrNull { it.source == n.id }?.label?.let { Text(it, fontSize = 12.sp, modifier = Modifier.padding(start = 16.dp)) }
        }
    }
}

@Composable
fun PulsingNode(label: String, colour: Color, pulsing: Boolean) {
    val alpha = if (pulsing) {
        val t = rememberInfiniteTransition(label = "pulse")
        val a by t.animateFloat(
            1f, 0.4f,
            infiniteRepeatable(tween(600), RepeatMode.Reverse), label = "pulseAlpha",
        )
        a
    } else 1f
    Box(
        Modifier.fillMaxWidth().alpha(alpha).background(colour, RoundedCornerShape(12.dp)).padding(12.dp),
    ) { Text(label, color = Color.White, fontWeight = if (pulsing) FontWeight.Bold else FontWeight.Normal) }
}

@Composable
fun HeroKpiCard(c: ComponentSpec) {
    Column(Modifier.fillMaxWidth().padding(8.dp).background(Color(0xFFEEEEEE), RoundedCornerShape(12.dp)).padding(16.dp)) {
        Text(c.str("entityLabel") ?: "", fontSize = 14.sp)
        Text("${c.props["value"] ?: "-"} ${c.str("unit") ?: ""}".trim(), fontSize = 32.sp, fontWeight = FontWeight.Bold)
        Text(c.str("attributeLabel") ?: "", fontSize = 14.sp)
    }
}

/** Thumb-zone dock in the 0.75H to 0.95H band with 64 dp controls placed by the Viewport_Verifier (Req 6.6, 8.7-8.9). */
@Composable
fun ThumbDock(dock: ComponentSpec, vp: Viewport, actions: RenderCellActions) {
    val controls = dock.props["controls"] as? List<*> ?: emptyList<Any>()
    val targets = dockTargets(vp, "SwipeToApprove" in controls)
    Box(Modifier.fillMaxSize()) {
        for (t in targets) {
            val w = (t.rect.x.end - t.rect.x.start).toFloat()
            val h = (t.rect.y.end - t.rect.y.start).toFloat()
            val mod = Modifier.offset(t.rect.x.start.dp, t.rect.y.start.dp).width(w.dp).height(h.dp)
            if (t.id == APPROVE_ID) SwipeToConfirm("Swipe to Approve", mod, actions.onApprove)
            else Box(mod.background(Color(0xFF1565C0), RoundedCornerShape(32.dp)).clickable { actions.onPinForDesk() }, Alignment.Center) {
                Text("Pin for Desk", color = Color.White, fontWeight = FontWeight.Bold)
            }
        }
    }
}

@Composable
fun SwipeToConfirm(label: String, modifier: Modifier, onConfirm: () -> Unit) {
    var track by remember { mutableFloatStateOf(0f) }
    var drag by remember { mutableFloatStateOf(0f) }
    Box(
        modifier.background(Color(0xFF2E7D32), RoundedCornerShape(32.dp))
            .onSizeChanged { track = it.width.toFloat() }
            .pointerInput(Unit) {
                detectHorizontalDragGestures(
                    onDragEnd = { if (swipeCommitted(drag, track)) onConfirm(); drag = 0f },
                    onDragCancel = { drag = 0f },
                ) { _, d -> drag = (drag + d).coerceAtLeast(0f) }
            },
        contentAlignment = Alignment.Center,
    ) { Text(label, color = Color.White, fontWeight = FontWeight.Bold) }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DeepAuditMobile(plan: RenderPlan, vp: Viewport, actions: RenderCellActions, modifier: Modifier = Modifier) {
    var summaryOpen by remember { mutableStateOf(false) }
    var chipOpen by remember { mutableStateOf(false) }
    var showAfter by remember { mutableStateOf(true) }
    Column(modifier.fillMaxSize()) {
        for (c in plan.components) {
            when (c.kind) {
                "HeaderSummaryBar" -> Text(
                    "Conflict summary",
                    Modifier.fillMaxWidth().background(Color(0xFFEEEEEE)).clickable { summaryOpen = true }.padding(12.dp),
                    fontWeight = FontWeight.Bold,
                )
                "CalloutBox" -> Text(c.str("text") ?: "", Modifier.fillMaxWidth().padding(8.dp).background(Color(0xFFFFF8E1)).padding(12.dp))
                "FoldedDagTD" -> FoldedDag(c)
                "EntityDeck" -> EntityDeck(c)
                "EpistemicChips" -> Text("Epistemic chips", Modifier.padding(8.dp).clickable { chipOpen = true }, fontSize = 14.sp)
                "InlineDiffCard" -> InlineDiffCard(c, showAfter, { showAfter = it }, actions)
                "PinForDesk" -> Text("Pin for Desk", Modifier.padding(8.dp).size(64.dp).clickable { actions.onPinForDesk() })
            }
        }
    }
    val sheetHeight = bottomSheetHeightDp(vp).dp
    if (summaryOpen) ModalBottomSheet(onDismissRequest = { summaryOpen = false }) {
        Column(Modifier.height(sheetHeight).padding(16.dp)) { Text(plan.components.firstOrNull { it.kind == "CalloutBox" }?.str("text") ?: "") }
    }
    if (chipOpen) ModalBottomSheet(onDismissRequest = { chipOpen = false }) {
        Column(Modifier.height(sheetHeight).padding(16.dp)) { Text("Epistemic detail") }
    }
}

@Composable
fun FoldedDag(c: ComponentSpec) {
    val nodes = c.props["nodes"] as? List<*> ?: emptyList<Any>()
    Column(Modifier.fillMaxWidth().padding(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        for (n in nodes) {
            val m = n as? Map<*, *> ?: continue
            Box(Modifier.fillMaxWidth().background(statusComposeColour(m["colour"] as? String), RoundedCornerShape(8.dp)).padding(8.dp)) {
                Text(m["id"].toString(), color = Color.White)
            }
        }
        (c.props["nominalPill"] as? String)?.let { Text(it, Modifier.background(Color(0xFFE0E0E0), RoundedCornerShape(50)).padding(horizontal = 12.dp, vertical = 4.dp)) }
    }
}

@Composable
fun EntityDeck(c: ComponentSpec) {
    val ids = c.props["entityIds"] as? List<*> ?: return
    if (ids.isEmpty()) return
    val pager = rememberPagerState { ids.size }
    HorizontalPager(pager, Modifier.fillMaxWidth()) { page ->
        Box(Modifier.fillMaxWidth().padding(8.dp).background(Color(0xFFF5F5F5), RoundedCornerShape(12.dp)).padding(16.dp)) {
            Text(ids[page].toString(), fontWeight = FontWeight.Bold)
        }
    }
}

@Composable
fun InlineDiffCard(c: ComponentSpec, showAfter: Boolean, onToggle: (Boolean) -> Unit, actions: RenderCellActions) {
    Column(Modifier.fillMaxWidth().padding(8.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Before", Modifier.clickable { onToggle(false) }.background(if (!showAfter) Color(0xFFBBDEFB) else Color(0xFFE0E0E0), RoundedCornerShape(50)).padding(8.dp))
            Text("After", Modifier.clickable { onToggle(true) }.background(if (showAfter) Color(0xFFBBDEFB) else Color(0xFFE0E0E0), RoundedCornerShape(50)).padding(8.dp))
        }
        Text(c.str("rationale") ?: "", Modifier.padding(vertical = 8.dp))
        if (c.props["approve"] == "TAP") SwipeToConfirm("Swipe to confirm", Modifier.fillMaxWidth().height(DOCK_CONTROL_DP.dp), actions.onApprove)
    }
}

/** Eyes-free cell: voice loop is driven elsewhere; the screen shows only the headline-free status (Req 6.4). */
@Composable
fun KineticScreen(plan: RenderPlan, modifier: Modifier = Modifier) {
    Box(modifier.fillMaxSize().background(Color.Black), contentAlignment = Alignment.Center) {
        Text("Listening", color = Color.White, fontSize = 24.sp, fontWeight = FontWeight.Bold)
    }
}
