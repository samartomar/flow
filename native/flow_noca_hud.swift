// Freefall-style native click-through overlay and floating live step guide HUD for Flow's NOCA mode.
//
// Zero external dependencies. Communicates over JSONL stdin/stdout:
//   stdin:  {"cmd":"state", ...} | {"cmd":"action", ...} | {"cmd":"hide"} | {"cmd":"quit"}
//   stdout: {"event":"ready", ...} | {"event":"stop_clicked"} | {"event":"steer_clicked"} | {"event":"takeover","reason":...}
//
// Process policy is `.accessory` and panels override `canBecomeKey`/`canBecomeMain` to `false`
// so the overlay and HUD buttons never steal focus from the target application.

import AppKit
import CoreGraphics
import Foundation

// MARK: - Constants

private let inputMark: Int64 = 0x464C4F57 // "FLOW" — matches flow_keys.swift INPUT_MARK
private let escKeyCode: Int64 = 53
private let guideWidth: CGFloat = 332
private let guideMarginRight: CGFloat = 16
private let guideMarginTop: CGFloat = 14
private let maxVisibleSteps = 6
private let tickInterval: TimeInterval = 1.0 / 60.0
private let mouseTakeoverWindow: TimeInterval = 0.30
private let mouseTakeoverDistance: CGFloat = 320.0
private let mouseDragTakeoverDistance: CGFloat = 120.0
private let takeoverGraceSec: TimeInterval = 1.8
private let doneAutoHideSec: TimeInterval = 3.0
private let failedAutoHideSec: TimeInterval = 6.5
private let pausedAutoHideSec: TimeInterval = 300.0
private let syntheticClickGuardSec: TimeInterval = 0.16
private let syntheticClickGuardRadius: CGFloat = 16.0

private let modifierKeyCodes: Set<Int64> = [54, 55, 56, 57, 58, 59, 60, 61, 62, 63]

// MARK: - Colors

private func hexColor(_ rgb: UInt32, alpha: CGFloat = 1.0) -> NSColor {
    let r = CGFloat((rgb >> 16) & 0xFF) / 255.0
    let g = CGFloat((rgb >> 8) & 0xFF) / 255.0
    let b = CGFloat(rgb & 0xFF) / 255.0
    return NSColor(srgbRed: r, green: g, blue: b, alpha: alpha)
}

private let cyanPrimary = hexColor(0x38BDF8)
private let cyanBright = hexColor(0x22D3EE)
private let amberPrimary = hexColor(0xF59E0B)
private let emeraldGood = hexColor(0x34D399)
private let crimsonStop = hexColor(0xEF4444)
private let cardBackground = hexColor(0x11151E, alpha: 0.90)
private let textPrimary = hexColor(0xF8FAFC)
private let textSecondary = hexColor(0xCBD5E1)
private let textMuted = hexColor(0x94A3B8)

// MARK: - JSON Helpers

private func emitJSON(_ object: [String: Any]) {
    guard JSONSerialization.isValidJSONObject(object),
          let data = try? JSONSerialization.data(withJSONObject: object, options: []) else {
        return
    }
    var line = data
    line.append(0x0A)
    try? FileHandle.standardOutput.write(contentsOf: line)
}

private func doubleVal(_ value: Any?) -> Double? {
    if let d = value as? Double { return d }
    if let i = value as? Int { return Double(i) }
    if let n = value as? NSNumber { return n.doubleValue }
    return nil
}

private func intVal(_ value: Any?) -> Int? {
    if let i = value as? Int { return i }
    if let d = value as? Double { return Int(d) }
    if let n = value as? NSNumber { return n.intValue }
    return nil
}

private func rectFromArray(_ value: Any?) -> CGRect? {
    guard let arr = value as? [Any], arr.count == 4,
          let x = doubleVal(arr[0]),
          let y = doubleVal(arr[1]),
          let w = doubleVal(arr[2]),
          let h = doubleVal(arr[3]),
          w > 0, h > 0 else {
        return nil
    }
    return CGRect(x: x, y: y, width: w, height: h)
}

private func easeOutCubic(_ t: CGFloat) -> CGFloat {
    let clamped = max(0, min(1, t))
    let inv = 1 - clamped
    return 1 - inv * inv * inv
}

// MARK: - Data Models

private struct StepItem {
    let id: String
    let label: String
    let profile: String
    let status: String // "completed" | "active" | "pending"
}

private struct ActionCue {
    let kind: String
    let point: CGPoint // top-left desktop coordinates
    let rect: CGRect?  // top-left desktop coordinates
    let label: String
}

private struct ActiveRipple {
    let point: CGPoint // top-left desktop coordinates
    let createdAt: TimeInterval
    let color: NSColor
}

private struct ActiveSpotlight {
    let rect: CGRect // top-left desktop coordinates
    let createdAt: TimeInterval
    let color: NSColor
}

private struct ActiveBadge {
    let anchor: CGPoint // top-left desktop coordinates
    let label: String
    let createdAt: TimeInterval
}

private struct NumberBadge {
    let n: Int
    let point: CGPoint // top-left desktop coordinates
    let rect: CGRect   // top-left desktop coordinates
}

private struct ActiveHighlight {
    let rect: CGRect   // top-left desktop coordinates
    let point: CGPoint // top-left desktop coordinates
    let label: String
    let createdAt: TimeInterval
}

// MARK: - Non-activating Panel

private final class NonActivatingPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

// MARK: - Full-Screen Click-Through Overlay View

private final class OverlayCanvasView: NSView {
    var active = false
    var showGlow = true
    var backgroundAxMode = false
    var status = "running"
    var glowFadeStart: TimeInterval = 0
    var primaryScreenHeight: CGFloat = 0

    // Animated pointing-hand cursor state in top-left desktop coordinates
    var cursorVisible = false
    var cursorFrom = CGPoint.zero
    var cursorTo = CGPoint.zero
    var cursorCurrent = CGPoint.zero
    var cursorMoveStart: TimeInterval = 0
    var cursorPressAt: TimeInterval = 0
    var cursorLastActivity: TimeInterval = 0
    var cursorTrail: [(time: TimeInterval, point: CGPoint)] = []

    var ripples: [ActiveRipple] = []
    var spotlights: [ActiveSpotlight] = []
    var badge: ActiveBadge?
    var numberBadges: [NumberBadge] = []
    var highlight: ActiveHighlight?

    private let cursorMoveDuration: TimeInterval = 0.24
    private let cursorPressDuration: TimeInterval = 0.22
    private let cursorTrailDuration: TimeInterval = 0.34
    private let rippleDuration: TimeInterval = 0.62
    private let spotlightDuration: TimeInterval = 1.25
    private let badgeDuration: TimeInterval = 1.35
    private let highlightDuration: TimeInterval = 5.5

    override var isFlipped: Bool { false }

    func convertTopLeftPoint(_ p: CGPoint) -> NSPoint {
        let localX = p.x - (window?.frame.origin.x ?? 0)
        let localY = (primaryScreenHeight - p.y) - (window?.frame.origin.y ?? 0)
        return NSPoint(x: localX, y: localY)
    }

    func convertTopLeftRect(_ r: CGRect) -> NSRect {
        let localX = r.origin.x - (window?.frame.origin.x ?? 0)
        let localY = (primaryScreenHeight - r.origin.y - r.size.height) - (window?.frame.origin.y ?? 0)
        return NSRect(x: localX, y: localY, width: r.size.width, height: r.size.height)
    }

    func applyCue(_ cue: ActionCue, now: TimeInterval) {
        let accent = status == "awaiting_input" ? amberPrimary : cyanBright
        if !cursorVisible {
            cursorFrom = cue.point
            cursorCurrent = cue.point
        } else {
            cursorFrom = cursorCurrent
        }
        cursorTo = cue.point
        cursorMoveStart = now
        cursorLastActivity = now
        cursorVisible = true

        if cue.kind != "move" && cue.kind != "move_pointer" {
            cursorPressAt = now
            ripples.append(ActiveRipple(point: cue.point, createdAt: now, color: accent))
            if ripples.count > 12 {
                ripples.removeFirst(ripples.count - 12)
            }
        }
        if let rect = cue.rect {
            spotlights.append(ActiveSpotlight(rect: rect, createdAt: now, color: accent))
            if spotlights.count > 8 {
                spotlights.removeFirst(spotlights.count - 8)
            }
        }
        if !cue.label.isEmpty {
            badge = ActiveBadge(anchor: cue.point, label: cue.label, createdAt: now)
        }
    }

    func clearEffects() {
        cursorVisible = false
        cursorTrail.removeAll()
        ripples.removeAll()
        spotlights.removeAll()
        badge = nil
    }

    func advance(now: TimeInterval) {
        if cursorVisible {
            let t = CGFloat((now - cursorMoveStart) / cursorMoveDuration)
            let eased = easeOutCubic(t)
            let nextPt = CGPoint(
                x: cursorFrom.x + (cursorTo.x - cursorFrom.x) * eased,
                y: cursorFrom.y + (cursorTo.y - cursorFrom.y) * eased
            )
            if hypot(nextPt.x - cursorCurrent.x, nextPt.y - cursorCurrent.y) > 2.5 {
                cursorTrail.append((time: now, point: nextPt))
                if cursorTrail.count > 18 {
                    cursorTrail.removeFirst(cursorTrail.count - 18)
                }
            }
            cursorCurrent = nextPt
        }
        cursorTrail.removeAll { now - $0.time > cursorTrailDuration }
        ripples.removeAll { now - $0.createdAt > rippleDuration }
        spotlights.removeAll { now - $0.createdAt > spotlightDuration }
        if let b = badge, now - b.createdAt > badgeDuration {
            badge = nil
        }
        if let h = highlight, now - h.createdAt > highlightDuration {
            highlight = nil
        }
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        let hasStandalone = !numberBadges.isEmpty || highlight != nil
        guard (active || hasStandalone), let ctx = NSGraphicsContext.current?.cgContext else { return }
        let now = ProcessInfo.processInfo.systemUptime

        if active && showGlow {
            drawEdgeGlow(ctx: ctx, now: now)
        }
        drawNumberBadges(ctx: ctx)
        drawHighlight(ctx: ctx, now: now)
        if active {
            drawSpotlights(ctx: ctx, now: now)
            drawRipples(ctx: ctx, now: now)
            drawCursor(ctx: ctx, now: now)
            drawBadge(ctx: ctx, now: now)
        }
    }

    private func drawEdgeGlow(ctx: CGContext, now: TimeInterval) {
        let fadeIn = easeOutCubic(CGFloat((now - glowFadeStart) / 0.24))
        let breathPhase = sin(now * (2.0 * Double.pi / 2.4))
        let breath = CGFloat(0.42 + 0.26 * (0.5 + 0.5 * breathPhase))
        let strength = fadeIn * breath
        guard strength > 0.005 else { return }

        let baseColor = status == "awaiting_input" ? amberPrimary : cyanPrimary
        let secondaryColor = status == "awaiting_input" ? amberPrimary : cyanBright
        let rect = bounds

        ctx.saveGState()
        // Ultra-subtle ambient takeover veil so the background immediately feels "agent-active"
        let veilAlpha: CGFloat = backgroundAxMode ? 0.014 : 0.032
        ctx.setFillColor(baseColor.withAlphaComponent(veilAlpha * fadeIn).cgColor)
        ctx.fill(rect)

        // Outer luminous stroke layers for a crisp perimeter halo
        let layers: [(inset: CGFloat, lineWidth: CGFloat, alpha: CGFloat, color: NSColor)] = [
            (1.2, 2.5, 0.85 * strength, secondaryColor),
            (3.6, 5.0, 0.48 * strength, baseColor),
            (8.0, 9.0, 0.24 * strength, baseColor),
            (15.0, 15.0, 0.12 * strength, baseColor),
        ]
        for layer in layers {
            let insetRect = rect.insetBy(dx: layer.inset, dy: layer.inset)
            guard insetRect.width > 0 && insetRect.height > 0 else { continue }
            let path = CGPath(roundedRect: insetRect, cornerWidth: 14, cornerHeight: 14, transform: nil)
            ctx.addPath(path)
            ctx.setStrokeColor(layer.color.withAlphaComponent(layer.alpha).cgColor)
            ctx.setLineWidth(layer.lineWidth)
            ctx.strokePath()
        }

        // Richer 52pt feathered ambient edge glow
        let edgeDepth: CGFloat = 52.0
        let edgeAlpha = 0.28 * strength
        let colors = [
            baseColor.withAlphaComponent(edgeAlpha).cgColor,
            baseColor.withAlphaComponent(0.0).cgColor,
        ] as CFArray
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        if let gradient = CGGradient(colorsSpace: colorSpace, colors: colors, locations: [0.0, 1.0]) {
            ctx.drawLinearGradient(
                gradient,
                start: CGPoint(x: rect.midX, y: rect.maxY),
                end: CGPoint(x: rect.midX, y: rect.maxY - edgeDepth),
                options: []
            )
            ctx.drawLinearGradient(
                gradient,
                start: CGPoint(x: rect.midX, y: rect.minY),
                end: CGPoint(x: rect.midX, y: rect.minY + edgeDepth),
                options: []
            )
            ctx.drawLinearGradient(
                gradient,
                start: CGPoint(x: rect.minX, y: rect.midY),
                end: CGPoint(x: rect.minX + edgeDepth, y: rect.midY),
                options: []
            )
            ctx.drawLinearGradient(
                gradient,
                start: CGPoint(x: rect.maxX, y: rect.midY),
                end: CGPoint(x: rect.maxX - edgeDepth, y: rect.midY),
                options: []
            )
        }
        ctx.restoreGState()
    }

    private func drawSpotlights(ctx: CGContext, now: TimeInterval) {
        for spot in spotlights {
            let age = now - spot.createdAt
            let progress = CGFloat(max(0, min(1, age / spotlightDuration)))
            let alpha: CGFloat
            if progress < 0.14 {
                alpha = easeOutCubic(progress / 0.14)
            } else {
                alpha = max(0, 1 - (progress - 0.14) / 0.86)
            }
            guard alpha > 0.01 else { continue }

            let viewRect = convertTopLeftRect(spot.rect).insetBy(dx: -3, dy: -3)
            let radius = min(10, min(viewRect.width, viewRect.height) / 3)
            let path = CGPath(roundedRect: viewRect, cornerWidth: radius, cornerHeight: radius, transform: nil)

            ctx.saveGState()
            ctx.setShadow(offset: .zero, blur: 10, color: spot.color.withAlphaComponent(0.55 * alpha).cgColor)
            ctx.addPath(path)
            ctx.setFillColor(spot.color.withAlphaComponent(0.14 * alpha).cgColor)
            ctx.fillPath()

            ctx.setShadow(offset: .zero, blur: 0, color: nil)
            ctx.addPath(path)
            ctx.setStrokeColor(spot.color.withAlphaComponent(0.92 * alpha).cgColor)
            ctx.setLineWidth(2.0)
            ctx.strokePath()
            ctx.restoreGState()
        }
    }

    private func drawRipples(ctx: CGContext, now: TimeInterval) {
        for ripple in ripples {
            let age = now - ripple.createdAt
            let t = CGFloat(max(0, min(1, age / rippleDuration)))
            guard t < 1 else { continue }

            let center = convertTopLeftPoint(ripple.point)
            ctx.saveGState()

            // Outer expanding ring
            let outerEased = easeOutCubic(t)
            let outerRadius = 6 + 38 * outerEased
            let outerAlpha = (1 - t) * 0.88
            let outerRect = CGRect(
                x: center.x - outerRadius,
                y: center.y - outerRadius,
                width: outerRadius * 2,
                height: outerRadius * 2
            )
            ctx.addEllipse(in: outerRect)
            ctx.setStrokeColor(ripple.color.withAlphaComponent(outerAlpha).cgColor)
            ctx.setLineWidth(2.4 * (1 - 0.55 * t))
            ctx.strokePath()

            // Delayed inner ring
            if t > 0.12 {
                let innerT = min(1, (t - 0.12) / 0.88)
                let innerEased = easeOutCubic(innerT)
                let innerRadius = 4 + 24 * innerEased
                let innerAlpha = (1 - innerT) * 0.65
                let innerRect = CGRect(
                    x: center.x - innerRadius,
                    y: center.y - innerRadius,
                    width: innerRadius * 2,
                    height: innerRadius * 2
                )
                ctx.addEllipse(in: innerRect)
                ctx.setStrokeColor(NSColor.white.withAlphaComponent(innerAlpha).cgColor)
                ctx.setLineWidth(1.6)
                ctx.strokePath()
            }

            // Crisp center flash
            if age < 0.18 {
                let flashAlpha = CGFloat(1 - age / 0.18) * 0.85
                let flashRadius: CGFloat = 5.5 + 3.0 * CGFloat(age / 0.18)
                let flashRect = CGRect(
                    x: center.x - flashRadius,
                    y: center.y - flashRadius,
                    width: flashRadius * 2,
                    height: flashRadius * 2
                )
                ctx.addEllipse(in: flashRect)
                ctx.setFillColor(NSColor.white.withAlphaComponent(flashAlpha).cgColor)
                ctx.fillPath()
            }

            ctx.restoreGState()
        }
    }

    private func drawCursor(ctx: CGContext, now: TimeInterval) {
        guard cursorVisible else { return }
        let accent = status == "awaiting_input" ? amberPrimary : cyanBright
        let tip = convertTopLeftPoint(cursorCurrent)

        // Smooth fading comet glide trail behind fingertip
        if cursorTrail.count >= 2 {
            ctx.saveGState()
            for i in 1..<cursorTrail.count {
                let prev = convertTopLeftPoint(cursorTrail[i - 1].point)
                let curr = convertTopLeftPoint(cursorTrail[i].point)
                let age = now - cursorTrail[i].time
                let frac = CGFloat(max(0, min(1, 1 - age / cursorTrailDuration)))
                ctx.beginPath()
                ctx.move(to: prev)
                ctx.addLine(to: curr)
                ctx.setStrokeColor(accent.withAlphaComponent(0.36 * frac).cgColor)
                ctx.setLineWidth(1.5 + 3.5 * frac)
                ctx.setLineCap(.round)
                ctx.strokePath()
            }
            ctx.restoreGState()
        }

        // Tactile press-down micro-animation synchronized with click ripple
        let pressAge = now - cursorPressAt
        let scale: CGFloat
        if pressAge >= 0 && pressAge < cursorPressDuration {
            let p = CGFloat(pressAge / cursorPressDuration)
            if p < 0.4 {
                scale = 1.0 - 0.12 * easeOutCubic(p / 0.4)
            } else {
                scale = 0.88 + 0.12 * easeOutCubic((p - 0.4) / 0.6)
            }
        } else {
            scale = 1.0
        }

        ctx.saveGState()
        // Subtle luminous dot right at the fingertip target
        let tipGlowRect = CGRect(x: tip.x - 5.5, y: tip.y - 5.5, width: 11, height: 11)
        ctx.setShadow(offset: .zero, blur: 10, color: accent.withAlphaComponent(0.95).cgColor)
        ctx.addEllipse(in: tipGlowRect)
        ctx.setFillColor(accent.withAlphaComponent(0.55).cgColor)
        ctx.fillPath()

        // Expressive pointing-hand vector cursor anchored with index fingertip at (0, 0)
        // AppKit coordinates: +y is up, -y is down.
        let hand = CGMutablePath()
        // Index finger pointing up-left toward exact target tip (0, 0)
        hand.move(to: CGPoint(x: 0.0, y: 0.0))
        hand.addCurve(to: CGPoint(x: 4.5, y: -1.6), control1: CGPoint(x: 1.8, y: 0.4), control2: CGPoint(x: 3.6, y: -0.2))
        hand.addLine(to: CGPoint(x: 9.6, y: -10.8))
        // Middle finger bump
        hand.addCurve(to: CGPoint(x: 13.8, y: -9.8), control1: CGPoint(x: 10.6, y: -8.6), control2: CGPoint(x: 12.8, y: -8.4))
        hand.addLine(to: CGPoint(x: 15.6, y: -12.8))
        // Ring finger bump
        hand.addCurve(to: CGPoint(x: 19.3, y: -12.2), control1: CGPoint(x: 16.4, y: -10.9), control2: CGPoint(x: 18.4, y: -10.8))
        hand.addLine(to: CGPoint(x: 20.6, y: -14.8))
        // Pinky bump
        hand.addCurve(to: CGPoint(x: 23.8, y: -15.4), control1: CGPoint(x: 21.5, y: -13.2), control2: CGPoint(x: 23.2, y: -13.5))
        // Outer palm & wrist
        hand.addCurve(to: CGPoint(x: 21.2, y: -27.2), control1: CGPoint(x: 25.0, y: -19.8), control2: CGPoint(x: 24.0, y: -24.5))
        hand.addLine(to: CGPoint(x: 11.4, y: -29.2))
        // Lower palm curving up to thumb
        hand.addCurve(to: CGPoint(x: 1.8, y: -20.2), control1: CGPoint(x: 6.8, y: -28.0), control2: CGPoint(x: 3.5, y: -24.0))
        // Thumb tucked left-up
        hand.addCurve(to: CGPoint(x: -2.2, y: -13.8), control1: CGPoint(x: -0.4, y: -18.2), control2: CGPoint(x: -2.6, y: -16.0))
        hand.addCurve(to: CGPoint(x: 2.2, y: -13.0), control1: CGPoint(x: -1.6, y: -12.0), control2: CGPoint(x: 0.6, y: -11.6))
        hand.addLine(to: CGPoint(x: 4.4, y: -15.6))
        // Back up inner side of index finger to tip
        hand.addLine(to: CGPoint(x: -0.6, y: -4.2))
        hand.addCurve(to: CGPoint(x: 0.0, y: 0.0), control1: CGPoint(x: -1.5, y: -2.0), control2: CGPoint(x: -1.0, y: -0.4))
        hand.closeSubpath()

        ctx.translateBy(x: tip.x, y: tip.y)
        ctx.scaleBy(x: scale, y: scale)

        ctx.setShadow(offset: CGSize(width: 0, height: -3), blur: 8, color: accent.withAlphaComponent(0.70).cgColor)
        ctx.addPath(hand)
        ctx.setFillColor(hexColor(0x0B1020, alpha: 0.96).cgColor)
        ctx.fillPath()

        ctx.setShadow(offset: .zero, blur: 0, color: nil)
        ctx.addPath(hand)
        ctx.setStrokeColor(NSColor.white.withAlphaComponent(0.96).cgColor)
        ctx.setLineWidth(1.6)
        ctx.setLineJoin(.round)
        ctx.setLineCap(.round)
        ctx.strokePath()

        ctx.addPath(hand)
        ctx.setStrokeColor(accent.withAlphaComponent(0.78).cgColor)
        ctx.setLineWidth(0.75)
        ctx.strokePath()
        ctx.restoreGState()

        // Always show a tiny frosted "NOCA" tag when no specific action badge is visible
        if badge == nil {
            drawCompactCursorTag(ctx: ctx, tip: tip, accent: accent)
        }
    }

    private func drawCompactCursorTag(ctx: CGContext, tip: CGPoint, accent: NSColor) {
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 9.5, weight: .bold),
            .foregroundColor: textPrimary.withAlphaComponent(0.92),
        ]
        let text = "NOCA" as NSString
        let size = text.size(withAttributes: attrs)
        let padX: CGFloat = 6
        let padY: CGFloat = 2.5
        let w = size.width + padX * 2
        let h = size.height + padY * 2
        var px = tip.x + 24
        var py = tip.y - 28
        if px + w > bounds.maxX - 10 { px = tip.x - w - 10 }
        px = max(bounds.minX + 8, min(px, bounds.maxX - w - 8))
        py = max(bounds.minY + 8, min(py, bounds.maxY - h - 8))
        let pill = CGRect(x: px, y: py, width: w, height: h)
        let path = CGPath(roundedRect: pill, cornerWidth: h / 2, cornerHeight: h / 2, transform: nil)
        ctx.saveGState()
        ctx.addPath(path)
        ctx.setFillColor(hexColor(0x0F172A, alpha: 0.86).cgColor)
        ctx.fillPath()
        ctx.addPath(path)
        ctx.setStrokeColor(accent.withAlphaComponent(0.55).cgColor)
        ctx.setLineWidth(0.9)
        ctx.strokePath()
        ctx.restoreGState()
        text.draw(at: NSPoint(x: px + padX, y: py + padY), withAttributes: attrs)
    }

    private func drawBadge(ctx: CGContext, now: TimeInterval) {
        guard let b = badge else { return }
        let age = now - b.createdAt
        let progress = CGFloat(max(0, min(1, age / badgeDuration)))
        let alpha: CGFloat = progress < 0.12
            ? easeOutCubic(progress / 0.12)
            : max(0, 1 - (progress - 0.55) / 0.45)
        guard alpha > 0.01 else { return }

        let anchor = convertTopLeftPoint(b.anchor)
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 11.5, weight: .semibold),
            .foregroundColor: textPrimary.withAlphaComponent(alpha),
        ]
        let text = b.label as NSString
        let size = text.size(withAttributes: attrs)
        let padX: CGFloat = 9
        let padY: CGFloat = 4
        let pillW = min(220, size.width + padX * 2)
        let pillH = size.height + padY * 2

        var px = anchor.x + 20
        var py = anchor.y - 16 - pillH / 2
        if px + pillW > bounds.maxX - 10 {
            px = anchor.x - pillW - 14
        }
        px = max(bounds.minX + 10, min(px, bounds.maxX - pillW - 10))
        py = max(bounds.minY + 10, min(py, bounds.maxY - pillH - 10))

        let pillRect = CGRect(x: px, y: py, width: pillW, height: pillH)
        let path = CGPath(roundedRect: pillRect, cornerWidth: pillH / 2, cornerHeight: pillH / 2, transform: nil)
        let accent = status == "awaiting_input" ? amberPrimary : cyanPrimary

        ctx.saveGState()
        ctx.setShadow(offset: CGSize(width: 0, height: -2), blur: 8, color: NSColor.black.withAlphaComponent(0.35 * alpha).cgColor)
        ctx.addPath(path)
        ctx.setFillColor(hexColor(0x0F172A, alpha: 0.92 * alpha).cgColor)
        ctx.fillPath()

        ctx.setShadow(offset: .zero, blur: 0, color: nil)
        ctx.addPath(path)
        ctx.setStrokeColor(accent.withAlphaComponent(0.65 * alpha).cgColor)
        ctx.setLineWidth(1.0)
        ctx.strokePath()
        ctx.restoreGState()

        let textRect = CGRect(x: px + padX, y: py + padY, width: pillW - padX * 2, height: size.height)
        text.draw(with: textRect, options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine], attributes: attrs)
    }

    private func drawNumberBadges(ctx: CGContext) {
        guard !numberBadges.isEmpty else { return }
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedDigitSystemFont(ofSize: 12.0, weight: .bold),
            .foregroundColor: textPrimary,
        ]
        for item in numberBadges {
            let targetRect = convertTopLeftRect(item.rect)
            if targetRect.width > 0 && targetRect.height > 0 {
                let outline = CGPath(roundedRect: targetRect, cornerWidth: 5, cornerHeight: 5, transform: nil)
                ctx.saveGState()
                ctx.addPath(outline)
                ctx.setStrokeColor(cyanPrimary.withAlphaComponent(0.36).cgColor)
                ctx.setLineWidth(1.0)
                ctx.strokePath()
                ctx.restoreGState()
            }
            let center = convertTopLeftPoint(item.point)
            let text = "\(item.n)" as NSString
            let tSize = text.size(withAttributes: attrs)
            let badgeW = max(24.0, tSize.width + 12.0)
            let badgeH: CGFloat = 22.0
            let bx = max(bounds.minX + 4, min(center.x - badgeW / 2.0, bounds.maxX - badgeW - 4))
            let by = max(bounds.minY + 4, min(center.y - badgeH / 2.0, bounds.maxY - badgeH - 4))
            let pill = CGRect(x: bx, y: by, width: badgeW, height: badgeH)
            let path = CGPath(roundedRect: pill, cornerWidth: badgeH / 2.0, cornerHeight: badgeH / 2.0, transform: nil)
            ctx.saveGState()
            ctx.setShadow(offset: CGSize(width: 0, height: -2), blur: 6, color: NSColor.black.withAlphaComponent(0.42).cgColor)
            ctx.addPath(path)
            ctx.setFillColor(hexColor(0x0F172A, alpha: 0.94).cgColor)
            ctx.fillPath()
            ctx.setShadow(offset: .zero, blur: 0, color: nil)
            ctx.addPath(path)
            ctx.setStrokeColor(cyanBright.withAlphaComponent(0.95).cgColor)
            ctx.setLineWidth(1.6)
            ctx.strokePath()
            ctx.restoreGState()
            text.draw(
                at: NSPoint(x: bx + (badgeW - tSize.width) / 2.0, y: by + (badgeH - tSize.height) / 2.0),
                withAttributes: attrs
            )
        }
    }

    private func drawHighlight(ctx: CGContext, now: TimeInterval) {
        guard let h = highlight else { return }
        let age = now - h.createdAt
        let remaining = highlightDuration - age
        guard remaining > 0 else { return }
        let fadeIn = easeOutCubic(CGFloat(min(1.0, age / 0.18)))
        let fadeOut = remaining < 0.55 ? CGFloat(remaining / 0.55) : 1.0
        let pulse = CGFloat(0.76 + 0.24 * (0.5 + 0.5 * sin(now * 5.0)))
        let alpha = fadeIn * fadeOut
        guard alpha > 0.01 else { return }

        let target = convertTopLeftRect(h.rect).insetBy(dx: -4, dy: -4)
        let tip = convertTopLeftPoint(h.point)
        let path = CGPath(roundedRect: target, cornerWidth: 9, cornerHeight: 9, transform: nil)
        ctx.saveGState()
        ctx.addPath(path)
        ctx.setFillColor(cyanPrimary.withAlphaComponent(0.14 * alpha * pulse).cgColor)
        ctx.fillPath()
        ctx.addPath(path)
        ctx.setStrokeColor(cyanBright.withAlphaComponent(0.95 * alpha).cgColor)
        ctx.setLineWidth(2.6)
        ctx.strokePath()
        let haloPath = CGPath(roundedRect: target.insetBy(dx: -3, dy: -3), cornerWidth: 12, cornerHeight: 12, transform: nil)
        ctx.addPath(haloPath)
        ctx.setStrokeColor(cyanPrimary.withAlphaComponent(0.45 * alpha * pulse).cgColor)
        ctx.setLineWidth(4.0)
        ctx.strokePath()
        ctx.restoreGState()

        if !h.label.isEmpty {
            let attrs: [NSAttributedString.Key: Any] = [
                .font: NSFont.systemFont(ofSize: 12.5, weight: .semibold),
                .foregroundColor: textPrimary.withAlphaComponent(alpha),
            ]
            let text = h.label as NSString
            let tSize = text.size(withAttributes: attrs)
            let padX: CGFloat = 10
            let padY: CGFloat = 5
            let w = min(260, tSize.width + padX * 2)
            let hgt = tSize.height + padY * 2
            var px = tip.x - w / 2.0
            var py = target.maxY + 10
            if py + hgt > bounds.maxY - 10 {
                py = target.minY - hgt - 10
            }
            px = max(bounds.minX + 10, min(px, bounds.maxX - w - 10))
            py = max(bounds.minY + 10, min(py, bounds.maxY - hgt - 10))
            let pill = CGRect(x: px, y: py, width: w, height: hgt)
            let pillPath = CGPath(roundedRect: pill, cornerWidth: hgt / 2.0, cornerHeight: hgt / 2.0, transform: nil)
            ctx.saveGState()
            ctx.setShadow(offset: CGSize(width: 0, height: -2), blur: 10, color: NSColor.black.withAlphaComponent(0.42 * alpha).cgColor)
            ctx.addPath(pillPath)
            ctx.setFillColor(hexColor(0x0F172A, alpha: 0.94 * alpha).cgColor)
            ctx.fillPath()
            ctx.setShadow(offset: .zero, blur: 0, color: nil)
            ctx.addPath(pillPath)
            ctx.setStrokeColor(cyanBright.withAlphaComponent(0.85 * alpha).cgColor)
            ctx.setLineWidth(1.3)
            ctx.strokePath()
            ctx.restoreGState()
            text.draw(
                with: CGRect(x: px + padX, y: py + padY, width: w - padX * 2, height: tSize.height),
                options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine],
                attributes: attrs
            )
        }
    }
}

// MARK: - Compact Pill Button (does not steal focus)

private final class HUDButton: NSButton {
    var fillColor: NSColor
    var hoverFillColor: NSColor
    var strokeColor: NSColor
    var labelColor: NSColor
    private var hovered = false
    private var tracking: NSTrackingArea?

    init(title: String, fill: NSColor, hoverFill: NSColor, stroke: NSColor, labelColor: NSColor) {
        self.fillColor = fill
        self.hoverFillColor = hoverFill
        self.strokeColor = stroke
        self.labelColor = labelColor
        super.init(frame: .zero)
        self.title = title
        isBordered = false
        setButtonType(.momentaryPushIn)
        font = NSFont.systemFont(ofSize: 10.5, weight: .semibold)
        wantsLayer = true
    }

    required init?(coder: NSCoder) { nil }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let tracking = tracking {
            removeTrackingArea(tracking)
        }
        let area = NSTrackingArea(
            rect: bounds,
            options: [.mouseEnteredAndExited, .activeAlways],
            owner: self,
            userInfo: nil
        )
        addTrackingArea(area)
        tracking = area
    }

    override func mouseEntered(with event: NSEvent) {
        hovered = true
        needsDisplay = true
    }

    override func mouseExited(with event: NSEvent) {
        hovered = false
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let radius = bounds.height / 2
        let path = CGPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5), cornerWidth: radius, cornerHeight: radius, transform: nil)
        ctx.addPath(path)
        ctx.setFillColor((hovered ? hoverFillColor : fillColor).cgColor)
        ctx.fillPath()
        ctx.addPath(path)
        ctx.setStrokeColor(strokeColor.cgColor)
        ctx.setLineWidth(1.0)
        ctx.strokePath()

        let attrs: [NSAttributedString.Key: Any] = [
            .font: font ?? NSFont.systemFont(ofSize: 10.5, weight: .semibold),
            .foregroundColor: labelColor,
        ]
        let nsTitle = title as NSString
        let size = nsTitle.size(withAttributes: attrs)
        let origin = NSPoint(x: (bounds.width - size.width) / 2, y: (bounds.height - size.height) / 2)
        nsTitle.draw(at: origin, withAttributes: attrs)
    }
}

// MARK: - Guide Card View

private final class GuideCardView: NSView {
    private let effectView = NSVisualEffectView()
    private let backdropView = NSView()
    private let statusDot = NSView()
    private let titleLabel = NSTextField(labelWithString: "NOCA")
    private let modelLabel = NSTextField(labelWithString: "")
    private let timerLabel = NSTextField(labelWithString: "0:00")
    private let steerButton = HUDButton(
        title: "Steer",
        fill: hexColor(0x0EA5E9, alpha: 0.22),
        hoverFill: hexColor(0x0EA5E9, alpha: 0.36),
        stroke: hexColor(0x38BDF8, alpha: 0.55),
        labelColor: hexColor(0xE0F2FE)
    )
    private let stopButton = HUDButton(
        title: "Stop",
        fill: hexColor(0xEF4444, alpha: 0.24),
        hoverFill: hexColor(0xEF4444, alpha: 0.40),
        stroke: hexColor(0xF87171, alpha: 0.65),
        labelColor: hexColor(0xFEE2E2)
    )
    private let resumeButton = HUDButton(
        title: "Resume",
        fill: hexColor(0x10B981, alpha: 0.26),
        hoverFill: hexColor(0x10B981, alpha: 0.42),
        stroke: hexColor(0x34D399, alpha: 0.70),
        labelColor: hexColor(0xD1FAE5)
    )
    private let endButton = HUDButton(
        title: "End",
        fill: hexColor(0x64748B, alpha: 0.28),
        hoverFill: hexColor(0x64748B, alpha: 0.44),
        stroke: hexColor(0x94A3B8, alpha: 0.60),
        labelColor: hexColor(0xF1F5F9)
    )
    private let queryLabel = NSTextField(labelWithString: "")
    private let dividerTop = NSView()
    private let dividerBottom = NSView()
    private let stepsContainer = NSView()
    private let actionLabel = NSTextField(labelWithString: "")
    private let hintLabel = NSTextField(labelWithString: "Esc to stop")

    var onStop: (() -> Void)?
    var onSteer: (() -> Void)?
    var onResume: (() -> Void)?
    var onEndVoice: (() -> Void)?

    private var accentColor = cyanPrimary
    private var stepRowViews: [NSView] = []
    private var pulsePhase: Double = 0
    private var currentStatus = "running"

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.cornerRadius = 14
        layer?.masksToBounds = true
        layer?.borderWidth = 1.0
        layer?.borderColor = cyanPrimary.withAlphaComponent(0.45).cgColor

        effectView.material = .hudWindow
        effectView.blendingMode = .behindWindow
        effectView.state = .active
        effectView.appearance = NSAppearance(named: .darkAqua)
        addSubview(effectView)

        backdropView.wantsLayer = true
        backdropView.layer?.backgroundColor = cardBackground.cgColor
        addSubview(backdropView)

        statusDot.wantsLayer = true
        statusDot.layer?.cornerRadius = 4
        statusDot.layer?.backgroundColor = cyanBright.cgColor
        addSubview(statusDot)

        titleLabel.font = NSFont.systemFont(ofSize: 11.5, weight: .bold)
        titleLabel.textColor = textPrimary
        addSubview(titleLabel)

        modelLabel.font = NSFont.systemFont(ofSize: 10, weight: .medium)
        modelLabel.textColor = textMuted
        modelLabel.lineBreakMode = .byTruncatingTail
        addSubview(modelLabel)

        timerLabel.font = NSFont.monospacedDigitSystemFont(ofSize: 10.5, weight: .medium)
        timerLabel.textColor = textSecondary
        timerLabel.alignment = .right
        addSubview(timerLabel)

        steerButton.target = self
        steerButton.action = #selector(steerTapped)
        addSubview(steerButton)

        stopButton.target = self
        stopButton.action = #selector(stopTapped)
        addSubview(stopButton)

        resumeButton.target = self
        resumeButton.action = #selector(resumeTapped)
        resumeButton.isHidden = true
        addSubview(resumeButton)

        endButton.target = self
        endButton.action = #selector(endTapped)
        endButton.isHidden = true
        addSubview(endButton)

        queryLabel.font = NSFont.systemFont(ofSize: 11.5, weight: .medium)
        queryLabel.textColor = textSecondary
        queryLabel.lineBreakMode = .byTruncatingTail
        queryLabel.maximumNumberOfLines = 1
        addSubview(queryLabel)

        dividerTop.wantsLayer = true
        dividerTop.layer?.backgroundColor = NSColor.white.withAlphaComponent(0.08).cgColor
        addSubview(dividerTop)

        addSubview(stepsContainer)

        dividerBottom.wantsLayer = true
        dividerBottom.layer?.backgroundColor = NSColor.white.withAlphaComponent(0.08).cgColor
        addSubview(dividerBottom)

        actionLabel.font = NSFont.systemFont(ofSize: 10.5, weight: .medium)
        actionLabel.textColor = cyanBright
        actionLabel.lineBreakMode = .byTruncatingTail
        addSubview(actionLabel)

        hintLabel.font = NSFont.systemFont(ofSize: 9.5, weight: .regular)
        hintLabel.textColor = textMuted.withAlphaComponent(0.85)
        hintLabel.alignment = .right
        addSubview(hintLabel)
    }

    required init?(coder: NSCoder) { nil }

    @objc private func stopTapped() { onStop?() }
    @objc private func steerTapped() { onSteer?() }
    @objc private func resumeTapped() { onResume?() }
    @objc private func endTapped() { onEndVoice?() }

    func updatePulse(now: TimeInterval) {
        pulsePhase = now
        let p = 0.5 + 0.5 * sin(now * (2.0 * Double.pi / 1.4))
        statusDot.layer?.opacity = Float(0.55 + 0.45 * p)
    }

    private var lastElapsedText = ""
    private var lastRenderedSignature = ""

    func updateTimerOnly(_ elapsedText: String) {
        if elapsedText != lastElapsedText {
            lastElapsedText = elapsedText
            timerLabel.stringValue = elapsedText
        }
    }

    func update(
        status: String,
        query: String,
        model: String,
        elapsedText: String,
        actionText: String,
        summaryText: String,
        summaryIsError: Bool,
        steps: [StepItem]
    ) -> CGFloat {
        currentStatus = status
        let isListening = status == "listening"
        let isDone = status == "done"
        let isFailed = status == "failed"
        let isPaused = status == "paused"
        let isAwaiting = status == "awaiting_input"
        accentColor = isFailed
            ? crimsonStop
            : ((isAwaiting || isPaused) ? amberPrimary : (isDone || isListening ? emeraldGood : cyanPrimary))
        layer?.borderColor = accentColor.withAlphaComponent(isFailed ? 0.68 : 0.50).cgColor
        statusDot.layer?.backgroundColor = (
            isFailed ? crimsonStop : ((isAwaiting || isPaused) ? amberPrimary : (isDone || isListening ? emeraldGood : cyanBright))
        ).cgColor
        actionLabel.textColor = isFailed ? hexColor(0xFCA5A5) : ((isAwaiting || isPaused) ? amberPrimary : (isDone ? emeraldGood : hexColor(0x7DD3FC)))

        // Compact sleek layout for multi-turn "listening", brief "done", "paused", and clear crimson "failed" states
        if isListening || isDone || isFailed || isPaused {
            let padX: CGFloat = 13
            let topRowH: CGFloat = 24
            let bodyH: CGFloat = isFailed ? 34 : 20
            let hasSummary = isPaused || (!summaryText.isEmpty && isListening)
            let summaryH: CGFloat = hasSummary ? 18 : 0
            let totalH = 12 + topRowH + 5 + bodyH + (hasSummary ? 4 + summaryH : 0) + 12

            steerButton.isHidden = true
            stopButton.isHidden = !isPaused
            resumeButton.isHidden = !isPaused
            timerLabel.isHidden = true
            dividerTop.isHidden = true
            stepsContainer.isHidden = true
            dividerBottom.isHidden = true
            actionLabel.isHidden = true
            hintLabel.isHidden = true
            endButton.isHidden = !(isListening || isFailed)
            endButton.title = isFailed ? "Dismiss" : "End"
            endButton.needsDisplay = true

            titleLabel.stringValue = isListening
                ? "NOCA · Listening"
                : (isPaused ? "NOCA · Paused" : (isFailed ? "NOCA · Failed" : "NOCA · Done"))
            titleLabel.textColor = isFailed ? hexColor(0xFEE2E2) : textPrimary
            modelLabel.stringValue = ""
            if isListening {
                queryLabel.stringValue = query.isEmpty ? "Speak a task, pause to send" : query
                queryLabel.maximumNumberOfLines = 1
                queryLabel.lineBreakMode = .byTruncatingTail
                queryLabel.textColor = textSecondary
            } else if isPaused {
                queryLabel.stringValue = query.isEmpty ? "Task paused" : query
                queryLabel.maximumNumberOfLines = 1
                queryLabel.lineBreakMode = .byTruncatingTail
                queryLabel.textColor = textPrimary
            } else if isFailed {
                queryLabel.stringValue = summaryText.isEmpty ? "Task failed." : summaryText
                queryLabel.maximumNumberOfLines = 2
                queryLabel.lineBreakMode = .byWordWrapping
                queryLabel.textColor = hexColor(0xFECACA)
            } else {
                queryLabel.stringValue = summaryText.isEmpty ? "Completed." : summaryText
                queryLabel.maximumNumberOfLines = 1
                queryLabel.lineBreakMode = .byTruncatingTail
                queryLabel.textColor = textPrimary
            }
            queryLabel.isHidden = false

            frame = NSRect(x: 0, y: 0, width: guideWidth, height: totalH)
            effectView.frame = bounds
            backdropView.frame = bounds

            var y = totalH - 12 - topRowH
            statusDot.frame = NSRect(x: padX, y: y + 8, width: 8, height: 8)
            if isPaused {
                let stopW: CGFloat = 46
                let resW: CGFloat = 60
                stopButton.frame = NSRect(x: guideWidth - padX - stopW, y: y + 2, width: stopW, height: 20)
                resumeButton.frame = NSRect(x: stopButton.frame.minX - 6 - resW, y: y + 2, width: resW, height: 20)
                titleLabel.frame = NSRect(x: padX + 14, y: y + 4, width: resumeButton.frame.minX - padX - 20, height: 16)
            } else if isListening || isFailed {
                let endW: CGFloat = isFailed ? 56 : 44
                endButton.frame = NSRect(x: guideWidth - padX - endW, y: y + 2, width: endW, height: 20)
                titleLabel.frame = NSRect(x: padX + 14, y: y + 4, width: endButton.frame.minX - padX - 20, height: 16)
            } else {
                titleLabel.frame = NSRect(x: padX + 14, y: y + 4, width: guideWidth - padX * 2 - 14, height: 16)
            }
            y -= (5 + bodyH)
            queryLabel.frame = NSRect(x: padX, y: y + 1, width: guideWidth - padX * 2, height: bodyH)
            if hasSummary {
                if isPaused {
                    actionLabel.isHidden = false
                    actionLabel.textColor = amberPrimary.withAlphaComponent(0.95)
                    actionLabel.stringValue = summaryText.isEmpty ? "Click Resume or say \"continue\"" : summaryText
                    y -= (4 + summaryH)
                    actionLabel.frame = NSRect(x: padX, y: y + 1, width: guideWidth - padX * 2, height: summaryH)
                } else {
                    let isErr = summaryIsError || summaryText.hasPrefix("Failed:")
                    actionLabel.isHidden = false
                    actionLabel.textColor = isErr ? hexColor(0xFCA5A5) : emeraldGood.withAlphaComponent(0.92)
                    actionLabel.stringValue = (isErr ? "✕ " : "✓ ") + summaryText
                    y -= (4 + summaryH)
                    actionLabel.frame = NSRect(x: padX, y: y + 1, width: guideWidth - padX * 2, height: summaryH)
                }
            }
            return totalH
        }

        // Standard active task checklist layout
        titleLabel.stringValue = "NOCA"
        titleLabel.textColor = textPrimary
        queryLabel.maximumNumberOfLines = 1
        queryLabel.lineBreakMode = .byTruncatingTail
        steerButton.isHidden = false
        stopButton.isHidden = false
        resumeButton.isHidden = true
        endButton.isHidden = true
        timerLabel.isHidden = false
        dividerTop.isHidden = false
        stepsContainer.isHidden = false
        dividerBottom.isHidden = false
        actionLabel.isHidden = false
        hintLabel.isHidden = false
        queryLabel.isHidden = false
        queryLabel.textColor = textSecondary

        modelLabel.stringValue = model
        lastElapsedText = elapsedText
        timerLabel.stringValue = elapsedText
        queryLabel.stringValue = query.isEmpty ? "Working on task…" : query
        actionLabel.stringValue = actionText.isEmpty
            ? (status == "planning" ? "Planning steps…" : (isAwaiting ? "Waiting for your input" : "Working…"))
            : actionText

        // Choose up to maxVisibleSteps centered around active step
        let visibleSteps = selectVisibleSteps(steps)
        let sig = status + "|" + visibleSteps.map { "\($0.id):\($0.status):\($0.label)" }.joined(separator: ";")
        if sig != lastRenderedSignature {
            lastRenderedSignature = sig
            rebuildStepRows(visibleSteps)
        }

        let padX: CGFloat = 13
        let topRowH: CGFloat = 24
        let queryH: CGFloat = 18
        let rowH: CGFloat = 20
        let stepsH = visibleSteps.isEmpty ? CGFloat(20) : CGFloat(visibleSteps.count) * rowH
        let footerH: CGFloat = 20

        let totalH = 12 + topRowH + 5 + queryH + 8 + 1 + 8 + stepsH + 8 + 1 + 7 + footerH + 10
        frame = NSRect(x: 0, y: 0, width: guideWidth, height: totalH)
        effectView.frame = bounds
        backdropView.frame = bounds

        var y = totalH - 12 - topRowH
        statusDot.frame = NSRect(x: padX, y: y + 8, width: 8, height: 8)
        titleLabel.frame = NSRect(x: padX + 14, y: y + 4, width: 40, height: 16)

        let stopW: CGFloat = 44
        let steerW: CGFloat = 46
        let btnH: CGFloat = 20
        stopButton.frame = NSRect(x: guideWidth - padX - stopW, y: y + 2, width: stopW, height: btnH)
        steerButton.frame = NSRect(x: stopButton.frame.minX - 6 - steerW, y: y + 2, width: steerW, height: btnH)
        timerLabel.frame = NSRect(x: steerButton.frame.minX - 42, y: y + 4, width: 36, height: 15)

        let modelX = titleLabel.frame.maxX + 4
        let modelW = max(0, timerLabel.frame.minX - modelX - 4)
        modelLabel.frame = NSRect(x: modelX, y: y + 5, width: modelW, height: 14)

        y -= (5 + queryH)
        queryLabel.frame = NSRect(x: padX, y: y, width: guideWidth - padX * 2, height: queryH)

        y -= 9
        dividerTop.frame = NSRect(x: padX, y: y, width: guideWidth - padX * 2, height: 1)

        y -= (8 + stepsH)
        stepsContainer.frame = NSRect(x: padX, y: y, width: guideWidth - padX * 2, height: stepsH)
        var rowY = stepsH - rowH
        for row in stepRowViews {
            row.frame = NSRect(x: 0, y: rowY, width: stepsContainer.bounds.width, height: rowH)
            rowY -= rowH
        }

        y -= 9
        dividerBottom.frame = NSRect(x: padX, y: y, width: guideWidth - padX * 2, height: 1)

        y -= (7 + footerH)
        let hintW: CGFloat = 66
        hintLabel.frame = NSRect(x: guideWidth - padX - hintW, y: y + 2, width: hintW, height: 15)
        actionLabel.frame = NSRect(x: padX, y: y + 2, width: hintLabel.frame.minX - padX - 6, height: 16)

        return totalH
    }

    private func selectVisibleSteps(_ steps: [StepItem]) -> [StepItem] {
        guard steps.count > maxVisibleSteps else { return steps }
        let activeIdx = steps.firstIndex(where: { $0.status == "active" }) ?? 0
        var start = max(0, activeIdx - 2)
        if start + maxVisibleSteps > steps.count {
            start = steps.count - maxVisibleSteps
        }
        return Array(steps[start..<(start + maxVisibleSteps)])
    }

    private func rebuildStepRows(_ steps: [StepItem]) {
        for v in stepRowViews { v.removeFromSuperview() }
        stepRowViews.removeAll()

        if steps.isEmpty {
            let row = NSView(frame: NSRect(x: 0, y: 0, width: guideWidth - 26, height: 20))
            let lbl = NSTextField(labelWithString: currentStatus == "planning" ? "Planning steps…" : "Executing task…")
            lbl.font = NSFont.systemFont(ofSize: 11, weight: .regular)
            lbl.textColor = textMuted
            lbl.frame = NSRect(x: 18, y: 2, width: row.bounds.width - 18, height: 16)
            row.addSubview(lbl)

            let dot = NSTextField(labelWithString: "●")
            dot.font = NSFont.systemFont(ofSize: 9, weight: .bold)
            dot.textColor = accentColor
            dot.frame = NSRect(x: 0, y: 2, width: 14, height: 16)
            row.addSubview(dot)

            stepsContainer.addSubview(row)
            stepRowViews.append(row)
            return
        }

        let width = guideWidth - 26
        for step in steps {
            let row = NSView(frame: NSRect(x: 0, y: 0, width: width, height: 20))
            let glyph: String
            let glyphColor: NSColor
            let lblFont: NSFont
            let lblColor: NSColor

            switch step.status {
            case "completed":
                glyph = "✓"
                glyphColor = emeraldGood
                lblFont = NSFont.systemFont(ofSize: 11, weight: .regular)
                lblColor = textMuted
            case "active":
                glyph = "●"
                glyphColor = currentStatus == "awaiting_input" ? amberPrimary : cyanBright
                lblFont = NSFont.systemFont(ofSize: 11, weight: .semibold)
                lblColor = textPrimary
            default:
                glyph = "○"
                glyphColor = textMuted.withAlphaComponent(0.6)
                lblFont = NSFont.systemFont(ofSize: 11, weight: .regular)
                lblColor = textMuted.withAlphaComponent(0.8)
            }

            let icon = NSTextField(labelWithString: glyph)
            icon.font = NSFont.systemFont(ofSize: step.status == "active" ? 9.5 : 11, weight: .bold)
            icon.textColor = glyphColor
            icon.alignment = .center
            icon.frame = NSRect(x: 0, y: step.status == "active" ? 2 : 1, width: 14, height: 17)
            row.addSubview(icon)

            let lbl = NSTextField(labelWithString: step.label)
            lbl.font = lblFont
            lbl.textColor = lblColor
            lbl.lineBreakMode = .byTruncatingTail
            lbl.frame = NSRect(x: 18, y: 1, width: width - 18, height: 17)
            row.addSubview(lbl)

            stepsContainer.addSubview(row)
            stepRowViews.append(row)
        }
    }
}

// MARK: - Physical Input Takeover Monitor

private final class TakeoverMonitor {
    private var tap: CFMachPort?
    private var runLoopSource: CFRunLoopSource?
    private var moveSamples: [(time: TimeInterval, x: CGFloat, y: CGFloat)] = []
    private var enabled = false

    var ignorePids: Set<Int64> = []
    var statusProvider: () -> String = { "running" }
    var takeoverModeProvider: () -> String = { "full" }
    var targetWindowRectProvider: () -> CGRect = { .zero }
    var activatedAtProvider: () -> TimeInterval = { 0 }
    var pillFrameProvider: () -> CGRect = { .zero }
    var guidePanelFrame: () -> CGRect = { .zero }
    var lastActionInfo: () -> (time: TimeInterval, point: CGPoint)? = { nil }
    var onTakeover: ((String, String, Int) -> Void)?
    var onPause: ((String, String, Int) -> Void)?

    func setEnabled(_ want: Bool) {
        if want == enabled { return }
        if want {
            start()
        } else {
            stop()
        }
    }

    private func start() {
        moveSamples.removeAll()
        guard CGPreflightListenEventAccess() else {
            enabled = false
            return
        }
        let mask: CGEventMask = (1 << CGEventType.keyDown.rawValue)
            | (1 << CGEventType.leftMouseDown.rawValue)
            | (1 << CGEventType.rightMouseDown.rawValue)
            | (1 << CGEventType.mouseMoved.rawValue)
            | (1 << CGEventType.leftMouseDragged.rawValue)
        let refcon = Unmanaged.passUnretained(self).toOpaque()
        guard let created = CGEvent.tapCreate(
            tap: .cgSessionEventTap,
            place: .headInsertEventTap,
            options: .listenOnly,
            eventsOfInterest: mask,
            callback: { _, type, event, info in
                guard let info = info else { return Unmanaged.passUnretained(event) }
                let monitor = Unmanaged<TakeoverMonitor>.fromOpaque(info).takeUnretainedValue()
                if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
                    if let tap = monitor.tap {
                        CGEvent.tapEnable(tap: tap, enable: true)
                    }
                    return Unmanaged.passUnretained(event)
                }
                monitor.handle(type: type, event: event)
                return Unmanaged.passUnretained(event)
            },
            userInfo: refcon
        ) else {
            enabled = false
            return
        }
        tap = created
        let source = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, created, 0)
        runLoopSource = source
        CFRunLoopAddSource(CFRunLoopGetMain(), source, .commonModes)
        CGEvent.tapEnable(tap: created, enable: true)
        enabled = true
    }

    func stop() {
        enabled = false
        moveSamples.removeAll()
        if let source = runLoopSource {
            CFRunLoopRemoveSource(CFRunLoopGetMain(), source, .commonModes)
            runLoopSource = nil
        }
        if let tap = tap {
            CGEvent.tapEnable(tap: tap, enable: false)
            CFMachPortInvalidate(tap)
            self.tap = nil
        }
    }

    private func handle(type: CGEventType, event: CGEvent) {
        guard enabled else { return }
        // Ignore Flow's own synthetic input
        if event.getIntegerValueField(.eventSourceUserData) == inputMark { return }
        let srcPid = event.getIntegerValueField(.eventSourceUnixProcessID)
        let now = ProcessInfo.processInfo.systemUptime
        let activatedAt = activatedAtProvider()
        let elapsedMs = max(0, Int((now - activatedAt) * 1000.0))

        // Escape ALWAYS triggers immediate takeover regardless of source PID, mode, or grace window
        let isBackgroundAx = takeoverModeProvider() == "background_ax"
        if type == .keyDown {
            let keyCode = event.getIntegerValueField(.keyboardEventKeycode)
            if keyCode == escKeyCode {
                trigger("escape", detail: "keyCode=53", elapsedMs: elapsedMs)
                return
            }
            if isBackgroundAx { return }
            if srcPid != 0 || ignorePids.contains(srcPid) { return }
            if now - activatedAt < takeoverGraceSec { return }
            if event.getIntegerValueField(.keyboardEventAutorepeat) != 0 { return }
            if modifierKeyCodes.contains(keyCode) { return }
            triggerPause("keyboard", detail: "keyCode=\(keyCode)", elapsedMs: elapsedMs)
            return
        }

        // Ignore all process-injected pointer events (e.g. NOCA computer_controller)
        if srcPid != 0 || ignorePids.contains(srcPid) { return }

        // Ignore non-Escape pointer input during the initial grace period after launch/pill-click
        if now - activatedAt < takeoverGraceSec { return }

        let loc = event.location

        // Ignore events near the last NOCA synthetic visual action
        if let last = lastActionInfo(), (now - last.time) <= syntheticClickGuardSec {
            let dx = loc.x - last.point.x
            let dy = loc.y - last.point.y
            if hypot(dx, dy) <= syntheticClickGuardRadius { return }
        }

        if type == .leftMouseDown || type == .rightMouseDown {
            let primaryH = NSScreen.screens.first?.frame.height ?? 0
            // Allow clicks on the floating Guide HUD's Stop/Steer/End buttons
            let panelFrame = guidePanelFrame()
            if !panelFrame.isEmpty {
                let appKitPt = CGPoint(x: loc.x, y: primaryH - loc.y)
                if panelFrame.insetBy(dx: -4, dy: -4).contains(appKitPt) {
                    return
                }
            }
            // Allow clicks on Flow's own bottom pill (top-left coordinates)
            let pillFrame = pillFrameProvider()
            if !pillFrame.isEmpty && pillFrame.insetBy(dx: -6, dy: -6).contains(loc) {
                return
            }
            if isBackgroundAx {
                let targetRect = targetWindowRectProvider()
                guard !targetRect.isEmpty && targetRect.insetBy(dx: -4, dy: -4).contains(loc) else {
                    return
                }
            }
            triggerPause("mouse_click", detail: "click=(\(Int(loc.x)),\(Int(loc.y)))", elapsedMs: elapsedMs)
            return
        }

        if type == .mouseMoved || type == .leftMouseDragged {
            if isBackgroundAx {
                moveSamples.removeAll()
                return
            }
            // Only abort on pointer motion while actively driving the desktop ("running")
            guard statusProvider() == "running" else {
                moveSamples.removeAll()
                return
            }
            moveSamples.append((time: now, x: loc.x, y: loc.y))
            let cutoff = now - mouseTakeoverWindow
            moveSamples.removeAll { $0.time < cutoff }
            if moveSamples.count >= 2 {
                var totalDist: CGFloat = 0
                for i in 1..<moveSamples.count {
                    let prev = moveSamples[i - 1]
                    let curr = moveSamples[i]
                    totalDist += hypot(curr.x - prev.x, curr.y - prev.y)
                }
                let threshold = type == .leftMouseDragged ? mouseDragTakeoverDistance : mouseTakeoverDistance
                if totalDist >= threshold {
                    triggerPause("mouse_move", detail: "dist=\(Int(totalDist))pt", elapsedMs: elapsedMs)
                }
            }
        }
    }

    private func trigger(_ reason: String, detail: String, elapsedMs: Int) {
        stop()
        onTakeover?(reason, detail, elapsedMs)
    }

    private func triggerPause(_ reason: String, detail: String, elapsedMs: Int) {
        stop()
        if let onPause = onPause {
            onPause(reason, detail, elapsedMs)
        } else {
            onTakeover?(reason, detail, elapsedMs)
        }
    }
}

// MARK: - App Controller

private final class HUDController: NSObject, NSApplicationDelegate {
    private var overlayPanel: NonActivatingPanel!
    private var overlayView: OverlayCanvasView!
    private var guidePanel: NonActivatingPanel!
    private var guideView: GuideCardView!
    private var timer: Timer?
    private let takeoverMonitor = TakeoverMonitor()

    private var active = false
    private var status = "running"
    private var query = ""
    private var model = ""
    private var summary = ""
    private var summaryIsError = false
    private var startedEpochMs: Double = 0
    private var actionText = ""
    private var steps: [StepItem] = []
    private var pendingSequence: [ActionCue] = []
    private var nextSequenceAt: TimeInterval = 0
    private var lastActionPoint: (time: TimeInterval, point: CGPoint)?
    private var takeoverEnabled = true
    private var takeoverMode: String = "full"
    private var targetWindowRect: CGRect = .zero
    private var activatedAt: TimeInterval = 0
    private var pillFrame: CGRect = .zero
    private var doneHideAt: TimeInterval = 0

    func applicationDidFinishLaunching(_ notification: Notification) {
        let screen = NSScreen.main ?? NSScreen.screens.first
        let screenFrame = screen?.frame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let primaryH = NSScreen.screens.first?.frame.height ?? screenFrame.height

        overlayPanel = NonActivatingPanel(
            contentRect: screenFrame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        overlayPanel.isOpaque = false
        overlayPanel.backgroundColor = .clear
        overlayPanel.hasShadow = false
        overlayPanel.ignoresMouseEvents = true
        overlayPanel.hidesOnDeactivate = false
        overlayPanel.sharingType = .readOnly
        overlayPanel.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.statusWindow)) + 1)
        overlayPanel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]

        overlayView = OverlayCanvasView(frame: NSRect(origin: .zero, size: screenFrame.size))
        overlayView.primaryScreenHeight = primaryH
        overlayPanel.contentView = overlayView

        guidePanel = NonActivatingPanel(
            contentRect: NSRect(x: 0, y: 0, width: guideWidth, height: 140),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        guidePanel.isOpaque = false
        guidePanel.backgroundColor = .clear
        guidePanel.hasShadow = true
        guidePanel.ignoresMouseEvents = false
        guidePanel.hidesOnDeactivate = false
        guidePanel.sharingType = .readOnly
        guidePanel.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.statusWindow)) + 2)
        guidePanel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]

        guideView = GuideCardView(frame: NSRect(x: 0, y: 0, width: guideWidth, height: 140))
        guideView.onStop = { [weak self] in
            self?.hideAll()
            emitJSON(["event": "stop_clicked"])
        }
        guideView.onSteer = {
            emitJSON(["event": "steer_clicked"])
        }
        guideView.onResume = {
            emitJSON(["event": "resume_clicked"])
        }
        guideView.onEndVoice = { [weak self] in
            self?.hideAll()
            emitJSON(["event": "end_voice_clicked"])
        }
        guidePanel.contentView = guideView

        takeoverMonitor.statusProvider = { [weak self] in
            self?.status ?? "running"
        }
        takeoverMonitor.takeoverModeProvider = { [weak self] in
            self?.takeoverMode ?? "full"
        }
        takeoverMonitor.targetWindowRectProvider = { [weak self] in
            self?.targetWindowRect ?? .zero
        }
        takeoverMonitor.activatedAtProvider = { [weak self] in
            self?.activatedAt ?? 0
        }
        takeoverMonitor.pillFrameProvider = { [weak self] in
            self?.pillFrame ?? .zero
        }
        takeoverMonitor.guidePanelFrame = { [weak self] in
            guard let self = self, self.active else { return .zero }
            return self.guidePanel.frame
        }
        takeoverMonitor.lastActionInfo = { [weak self] in
            self?.lastActionPoint
        }
        takeoverMonitor.onTakeover = { [weak self] reason, detail, elapsedMs in
            self?.hideAll()
            emitJSON(["event": "takeover", "reason": reason, "detail": detail, "elapsed_ms": elapsedMs])
        }
        takeoverMonitor.onPause = { [weak self] reason, detail, elapsedMs in
            guard let self = self else { return }
            self.status = "paused"
            self.takeoverEnabled = false
            self.pendingSequence.removeAll()
            self.overlayView.active = false
            self.overlayView.showGlow = false
            self.overlayView.clearEffects()
            self.overlayPanel.orderOut(nil)
            self.doneHideAt = ProcessInfo.processInfo.systemUptime + pausedAutoHideSec
            self.layoutGuidePanel()
            self.guidePanel.orderFrontRegardless()
            emitJSON(["event": "paused", "reason": reason, "detail": detail, "elapsed_ms": elapsedMs])
        }

        startStdinReader()
        emitJSON([
            "event": "ready",
            "screen_w": Int(screenFrame.width),
            "screen_h": Int(screenFrame.height),
        ])
    }

    private func startStdinReader() {
        DispatchQueue.global(qos: .userInteractive).async { [weak self] in
            while let line = readLine(strippingNewline: true) {
                guard !line.isEmpty,
                      let data = line.data(using: .utf8),
                      let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                    continue
                }
                DispatchQueue.main.async {
                    self?.handleCommand(obj)
                }
            }
            DispatchQueue.main.async {
                NSApplication.shared.terminate(nil)
            }
        }
    }

    private func handleCommand(_ obj: [String: Any]) {
        guard let cmd = obj["cmd"] as? String else { return }
        switch cmd {
        case "state":
            handleState(obj)
        case "action":
            handleAction(obj)
        case "numbers":
            handleNumbers(obj)
        case "highlight":
            handleHighlight(obj)
        case "hide":
            hideAll()
        case "quit":
            hideAll()
            NSApplication.shared.terminate(nil)
        default:
            break
        }
    }

    private func handleState(_ obj: [String: Any]) {
        let wantActive = (obj["active"] as? Bool) ?? false
        if !wantActive {
            hideAll()
            return
        }
        let wasActive = active
        let prevStatus = status
        let now = ProcessInfo.processInfo.systemUptime
        active = true
        status = (obj["status"] as? String) ?? "running"
        query = (obj["query"] as? String) ?? query
        model = (obj["model"] as? String) ?? model
        if let sum = obj["summary"] as? String {
            summary = sum
        } else if status == "planning" || status == "running" {
            summary = ""
        }
        summaryIsError = (obj["summary_is_error"] as? Bool) ?? false
        if let pf = rectFromArray(obj["pill_frame"]) {
            pillFrame = pf
        }
        if let mode = obj["takeover_mode"] as? String, mode == "background_ax" {
            takeoverMode = "background_ax"
        } else {
            takeoverMode = "full"
        }
        targetWindowRect = rectFromArray(obj["target_window_rect"]) ?? .zero
        if let started = doubleVal(obj["started_epoch_ms"]), started > 0 {
            startedEpochMs = started
        } else if startedEpochMs <= 0 {
            startedEpochMs = Date().timeIntervalSince1970 * 1000.0
        }
        actionText = (obj["action_label"] as? String) ?? ""
        if let rawSteps = obj["steps"] as? [[String: Any]] {
            steps = rawSteps.map { entry in
                StepItem(
                    id: (entry["id"] as? String) ?? "",
                    label: (entry["label"] as? String) ?? "",
                    profile: (entry["profile"] as? String) ?? "",
                    status: (entry["status"] as? String) ?? "pending"
                )
            }
        }
        if let ignore = obj["ignore_pids"] as? [Any] {
            takeoverMonitor.ignorePids = Set(ignore.compactMap { intVal($0).map { Int64($0) } })
        }
        let isPassive = (status == "listening" || status == "done" || status == "failed" || status == "paused")
        let wantGlow = (obj["glow"] as? Bool) ?? !isPassive
        if let tk = obj["takeover_enabled"] as? Bool {
            takeoverEnabled = tk && !isPassive
        } else {
            takeoverEnabled = !isPassive
        }

        let wasPassive = (prevStatus == "listening" || prevStatus == "done" || prevStatus == "failed" || prevStatus == "paused")
        if (!wasActive || wasPassive) && !isPassive {
            activatedAt = now
        }
        if status == "done" {
            doneHideAt = now + doneAutoHideSec
        } else if status == "failed" {
            doneHideAt = now + failedAutoHideSec
        } else if status == "paused" {
            doneHideAt = now + pausedAutoHideSec
        } else {
            doneHideAt = 0
        }

        let screen = NSScreen.main ?? NSScreen.screens.first
        let screenFrame = screen?.frame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let primaryH = NSScreen.screens.first?.frame.height ?? screenFrame.height
        overlayPanel.setFrame(screenFrame, display: false)
        overlayView.frame = NSRect(origin: .zero, size: screenFrame.size)
        overlayView.primaryScreenHeight = primaryH
        overlayView.active = wantGlow
        overlayView.showGlow = wantGlow
        overlayView.backgroundAxMode = (takeoverMode == "background_ax")
        overlayView.status = status
        if !wasActive || wasPassive {
            overlayView.glowFadeStart = now
            overlayView.clearEffects()
            if wantGlow {
                // Start the pointing hand smoothly from near the top-right guide card
                let startX = Double(screenFrame.maxX - guideWidth - 52)
                let startY = Double(screenFrame.minY + 112)
                let startPt = CGPoint(x: startX, y: startY)
                overlayView.cursorFrom = startPt
                overlayView.cursorTo = startPt
                overlayView.cursorCurrent = startPt
                overlayView.cursorMoveStart = now
                overlayView.cursorLastActivity = now
                overlayView.cursorVisible = true
            }
        }

        layoutGuidePanel()
        if wantGlow {
            overlayPanel.orderFrontRegardless()
        } else {
            overlayPanel.orderOut(nil)
        }
        guidePanel.orderFrontRegardless()
        ensureTimer()
        takeoverMonitor.setEnabled(takeoverEnabled)
        overlayView.needsDisplay = true
    }

    private func handleAction(_ obj: [String: Any]) {
        guard active else { return }
        let now = ProcessInfo.processInfo.systemUptime
        var cues: [ActionCue] = []
        if let seq = obj["sequence"] as? [[String: Any]], !seq.isEmpty {
            for item in seq {
                if let cue = parseCue(item) {
                    cues.append(cue)
                }
            }
        } else if let cue = parseCue(obj) {
            cues.append(cue)
        }
        guard let first = cues.first else { return }
        lastActionPoint = (time: now, point: first.point)
        overlayView.applyCue(first, now: now)
        if cues.count > 1 {
            pendingSequence = Array(cues.dropFirst())
            nextSequenceAt = now + 0.14
        } else {
            pendingSequence.removeAll()
        }
        ensureTimer()
        overlayView.needsDisplay = true
    }

    private func parseCue(_ obj: [String: Any]) -> ActionCue? {
        guard let x = doubleVal(obj["x"]), let y = doubleVal(obj["y"]) else { return nil }
        let kind = (obj["kind"] as? String) ?? "click"
        let rect = rectFromArray(obj["rect"])
        let label = (obj["label"] as? String) ?? ""
        return ActionCue(kind: kind, point: CGPoint(x: x, y: y), rect: rect, label: label)
    }

    private func elapsedText() -> String {
        let nowMs = Date().timeIntervalSince1970 * 1000.0
        let sec = max(0, Int((nowMs - startedEpochMs) / 1000.0))
        let mins = sec / 60
        let rem = sec % 60
        return String(format: "%d:%02d", mins, rem)
    }

    private func layoutGuidePanel() {
        let height = guideView.update(
            status: status,
            query: query,
            model: model,
            elapsedText: elapsedText(),
            actionText: actionText,
            summaryText: summary,
            summaryIsError: summaryIsError,
            steps: steps
        )
        let screen = NSScreen.main ?? NSScreen.screens.first
        let visible = screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let originX = visible.maxX - guideWidth - guideMarginRight
        let originY = visible.maxY - height - guideMarginTop
        guidePanel.setFrame(NSRect(x: originX, y: originY, width: guideWidth, height: height), display: true)
    }

    private func ensureTimer() {
        if timer != nil { return }
        let t = Timer(timeInterval: tickInterval, repeats: true) { [weak self] _ in
            self?.tick()
        }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    private func stopTimer() {
        timer?.invalidate()
        timer = nil
    }

    private func ensureOverlayFrame() {
        let screen = NSScreen.main ?? NSScreen.screens.first
        let screenFrame = screen?.frame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let primaryH = NSScreen.screens.first?.frame.height ?? screenFrame.height
        overlayPanel.setFrame(screenFrame, display: false)
        overlayView.frame = NSRect(origin: .zero, size: screenFrame.size)
        overlayView.primaryScreenHeight = primaryH
    }

    private func handleNumbers(_ obj: [String: Any]) {
        let rawItems = (obj["items"] as? [[String: Any]]) ?? []
        if rawItems.isEmpty {
            overlayView.numberBadges.removeAll()
            overlayView.needsDisplay = true
            if !active && overlayView.highlight == nil {
                overlayPanel.orderOut(nil)
            }
            return
        }
        var parsed: [NumberBadge] = []
        for item in rawItems {
            guard let n = intVal(item["n"]),
                  let bx = doubleVal(item["bx"]),
                  let by = doubleVal(item["by"]) else {
                continue
            }
            let rect = rectFromArray(item["rect"]) ?? CGRect(x: bx - 12, y: by - 12, width: 24, height: 24)
            parsed.append(NumberBadge(n: n, point: CGPoint(x: bx, y: by), rect: rect))
        }
        ensureOverlayFrame()
        overlayView.numberBadges = parsed
        overlayPanel.orderFrontRegardless()
        overlayView.needsDisplay = true
    }

    private func handleHighlight(_ obj: [String: Any]) {
        guard let x = doubleVal(obj["x"]), let y = doubleVal(obj["y"]) else { return }
        let rect = rectFromArray(obj["rect"]) ?? CGRect(x: x - 28, y: y - 18, width: 56, height: 36)
        let label = (obj["label"] as? String) ?? ""
        ensureOverlayFrame()
        overlayView.highlight = ActiveHighlight(
            rect: rect,
            point: CGPoint(x: x, y: y),
            label: label,
            createdAt: ProcessInfo.processInfo.systemUptime
        )
        overlayPanel.orderFrontRegardless()
        ensureTimer()
        overlayView.needsDisplay = true
    }

    private func tick() {
        let now = ProcessInfo.processInfo.systemUptime
        if !active {
            overlayView.advance(now: now)
            overlayView.needsDisplay = true
            if overlayView.highlight == nil {
                stopTimer()
                if overlayView.numberBadges.isEmpty {
                    overlayPanel.orderOut(nil)
                }
            }
            return
        }
        if doneHideAt > 0 && now >= doneHideAt {
            hideAll()
            return
        }
        if !pendingSequence.isEmpty && now >= nextSequenceAt {
            let next = pendingSequence.removeFirst()
            lastActionPoint = (time: now, point: next.point)
            overlayView.applyCue(next, now: now)
            if !pendingSequence.isEmpty {
                nextSequenceAt = now + 0.14
            }
        }
        overlayView.advance(now: now)
        overlayView.needsDisplay = true
        guideView.updatePulse(now: now)
        guideView.updateTimerOnly(elapsedText())
    }

    private func hideAll() {
        active = false
        doneHideAt = 0
        takeoverMode = "full"
        targetWindowRect = .zero
        pendingSequence.removeAll()
        takeoverMonitor.setEnabled(false)
        overlayView.active = false
        overlayView.clearEffects()
        overlayView.highlight = nil
        if overlayView.numberBadges.isEmpty {
            stopTimer()
            overlayPanel.orderOut(nil)
        } else {
            overlayView.needsDisplay = true
        }
        guidePanel.orderOut(nil)
        startedEpochMs = 0
    }
}

// MARK: - Entry Point

@main
struct FlowNocaHUD {
    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let controller = HUDController()
        app.delegate = controller
        app.run()
    }
}
