package de.mhh.digimob.feature.training.domain

import assertk.assertThat
import assertk.assertions.containsExactly
import assertk.assertions.isEqualTo
import assertk.assertions.isFalse
import assertk.assertions.isTrue
import org.junit.jupiter.api.Test

class NodDetectorTest {

    private val nod = NodDetector()

    /** Hoehen im Abstand von 0.1 s; das Ergebnis je Bild. */
    private fun feed(vararg heights: Double, start: Double = 0.0) =
        heights.mapIndexed { i, h -> nod.update(head(h), start + 0.1 * i) }

    @Test
    fun `zweimal runter und wieder hoch, genau beim zweiten Hochkommen`() {
        assertThat(feed(1.0, 1.0, 0.8, 0.8, 0.95, 1.0, 0.8, 0.8, 0.95, 1.0))
            .containsExactly(false, false, false, false, false, false, false, false, true, false)
    }

    @Test
    fun `ein einzelnes Nicken ueberspringt nicht, das dritte beginnt von vorn`() {
        assertThat(feed(1.0, 1.0, 0.8, 1.0, 1.0, 1.0, 1.0).any { it }).isFalse()
        nod.reset()
        // drei Nicken: das zweite loest aus, das dritte ist wieder ein erstes
        assertThat(feed(1.0, 0.8, 1.0, 1.0, 0.8, 1.0, 1.0, 0.8, 1.0).count { it }).isEqualTo(1)
    }

    @Test
    fun `zwei Nicken weiter auseinander als das Fenster zaehlen nicht zusammen`() {
        feed(1.0, 0.8, 1.0)
        val later = 0.2 + NodDetector.DOUBLE_NOD_SECONDS + 0.5
        assertThat(feed(1.0, 0.8, 1.0, start = later).any { it }).isFalse()
        // das spaete ist jetzt das erste: ein weiteres gleich danach loest aus
        assertThat(feed(1.0, 0.8, 1.0, start = later + 0.3).last()).isTrue()
    }

    @Test
    fun `nur ein bisschen runter ist kein Nicken`() {
        assertThat(feed(1.0, 0.9, 1.0, 0.9, 1.0, 0.9, 1.0, 0.9, 1.0).any { it }).isFalse()
    }

    @Test
    fun `langsames Absinken und Zurueckkommen ist kein Nicken`() {
        // 0.05 Schulterbreiten je halbe Sekunde: das Fenster sinkt mit
        val down = (0..20).map { 1.0 - 0.01 * it }
        val heights = down + down.reversed() + down + down.reversed()
        assertThat(heights.mapIndexed { i, h -> nod.update(head(h), 0.1 * i) }.any { it }).isFalse()
    }

    @Test
    fun `zu lange unten ist kein Nicken`() {
        feed(1.0, 0.8, 1.0)                                                 // ein echtes erstes
        val heights = listOf(1.0, 0.8) + List(16) { 0.8 } + listOf(1.0)    // 1.7 s unten
        assertThat(heights.mapIndexed { i, h -> nod.update(head(h), 0.3 + 0.1 * i) }.any { it }).isFalse()
    }

    @Test
    fun `keine Pose zwischen zwei Nicken behaelt das erste, reset vergisst es`() {
        feed(1.0, 0.8, 1.0)
        nod.update(null, 0.3)
        nod.update(head(1.0, visibility = 0.2), 0.4)
        assertThat(feed(1.0, 0.8, 1.0, start = 0.5).last()).isTrue()
        feed(1.0, 0.8, 1.0, start = 1.0)
        nod.reset()
        assertThat(feed(1.0, 0.8, 1.0, start = 1.5).any { it }).isFalse()
    }

    @Test
    fun `verdeckte Schultern oder keine Pose setzen zurueck`() {
        feed(1.0, 0.8, 1.0, start = -1.0)                                   // ein echtes erstes
        nod.update(head(1.0), 0.0)
        nod.update(head(0.8), 0.1)
        nod.update(head(0.9, visibility = 0.2), 0.2)
        assertThat(nod.update(head(1.0), 0.3)).isFalse()
        nod.update(head(0.8), 0.4)
        nod.update(null, 0.5)
        assertThat(nod.update(head(1.0), 0.6)).isFalse()
    }
}
