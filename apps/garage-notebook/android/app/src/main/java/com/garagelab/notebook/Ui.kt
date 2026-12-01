package com.garagelab.notebook

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView

/** The dark workshop look, built in code so the app needs no libraries. Colours live in res/values/colors.xml. */
object Ui {
    fun dp(context: Context, value: Int): Int = (value * context.resources.displayMetrics.density).toInt()

    fun color(context: Context, id: Int): Int = context.getColor(id)

    fun shape(fill: Int, radiusPx: Float, stroke: Int? = null, strokePx: Int = 0, oval: Boolean = false) = GradientDrawable().apply {
        setColor(fill)
        if (oval) shape = GradientDrawable.OVAL else cornerRadius = radiusPx
        if (stroke != null) setStroke(strokePx, stroke)
    }

    private fun ripple(context: Context, content: GradientDrawable) =
        RippleDrawable(ColorStateList.valueOf(color(context, R.color.accent_dark) and 0x55FFFFFF), content, null)

    /** A rounded dark panel. Views are added to the returned layout. */
    fun card(context: Context, raised: Boolean = false): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        val pad = dp(context, 16)
        setPadding(pad, pad, pad, pad)
        background = shape(
            color(context, if (raised) R.color.surface_raised else R.color.surface), dp(context, 20).toFloat(),
            color(context, R.color.outline), dp(context, 1),
        )
    }

    fun sectionLabel(context: Context, text: String) = TextView(context).apply {
        this.text = text.uppercase()
        textSize = 11f
        letterSpacing = 0.12f
        typeface = Typeface.DEFAULT_BOLD
        setTextColor(color(context, R.color.text_muted))
    }

    fun body(context: Context, size: Float = 17f, muted: Boolean = false) = TextView(context).apply {
        textSize = size
        setLineSpacing(0f, 1.15f)
        setTextColor(color(context, if (muted) R.color.text_muted else R.color.text))
        setTextIsSelectable(true)
    }

    /** A rounded button: filled with the accent, or an outline. */
    fun pill(context: Context, label: String, filled: Boolean = false, onClick: () -> Unit): Button = Button(context).apply {
        text = label
        isAllCaps = false
        textSize = 15f
        typeface = Typeface.DEFAULT_BOLD
        stateListAnimator = null
        minHeight = dp(context, 48)
        minimumHeight = dp(context, 48)
        val pad = dp(context, 20)
        setPadding(pad, 0, pad, 0)
        val fill = if (filled) color(context, R.color.accent) else color(context, R.color.surface_raised)
        val stroke = if (filled) null else color(context, R.color.outline)
        background = ripple(context, shape(fill, dp(context, 24).toFloat(), stroke, dp(context, 1)))
        setTextColor(color(context, if (filled) R.color.on_accent else R.color.text))
        setOnClickListener { onClick() }
    }

    fun input(context: Context, field: EditText, hintText: String) {
        field.hint = hintText
        field.textSize = 16f
        field.setTextColor(color(context, R.color.text))
        field.setHintTextColor(color(context, R.color.text_muted))
        val pad = dp(context, 14)
        field.setPadding(pad, pad, pad, pad)
        field.background = shape(color(context, R.color.surface), dp(context, 16).toFloat(), color(context, R.color.outline), dp(context, 1))
    }

    fun gap(context: Context, heightDp: Int) = View(context).apply {
        layoutParams = LinearLayout.LayoutParams(1, dp(context, heightDp))
    }

    /** The big round record button's look in each state. */
    enum class Mic { IDLE, LISTENING, THINKING }

    fun styleMic(context: Context, button: Button, state: Mic) {
        val (fill, label, textColor) = when (state) {
            Mic.IDLE -> Triple(R.color.accent, "Tap to talk", R.color.on_accent)
            Mic.LISTENING -> Triple(R.color.danger, "Listening\nTap to stop", R.color.on_accent)
            Mic.THINKING -> Triple(R.color.surface_raised, "Thinking...", R.color.text_muted)
        }
        button.text = label
        button.isEnabled = state != Mic.THINKING
        button.setTextColor(color(context, textColor))
        val ring = if (state == Mic.IDLE) R.color.accent_dark else R.color.outline
        button.background = ripple(
            context, shape(color(context, fill), 0f, color(context, ring), dp(context, 6), oval = true),
        )
    }

    fun centered(context: Context, view: View, widthDp: Int, heightDp: Int): LinearLayout = LinearLayout(context).apply {
        gravity = Gravity.CENTER
        addView(view, LinearLayout.LayoutParams(dp(context, widthDp), dp(context, heightDp)))
    }
}
