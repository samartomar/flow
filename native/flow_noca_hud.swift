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

private let defaultFlowEventMarker: Int64 = 0x464C4F57 // "FLOW" — matches flow_keys.swift INPUT_MARK & flow_noca_ctrl.swift
private let flowEventMarkerConfig: (marker: Int64, isSessionSecret: Bool) = {
    if let raw = ProcessInfo.processInfo.environment["FLOW_NOCA_EVENT_MARKER"]?
        .trimmingCharacters(in: .whitespacesAndNewlines),
       !raw.isEmpty,
       let parsed = Int64(raw),
       parsed != 0 {
        return (parsed, true)
    }
    return (defaultFlowEventMarker, false)
}()
private let flowEventMarker: Int64 = flowEventMarkerConfig.marker
private let hasSessionEventMarker: Bool = flowEventMarkerConfig.isSessionSecret

private func shouldIgnoreSyntheticEvent(_ event: NSEvent, ignorePids: Set<Int64>) -> Bool {
    guard let cg = event.cgEvent else { return false }
    let srcPid = cg.getIntegerValueField(.eventSourceUnixProcessID)
    let selfPid = Int64(ProcessInfo.processInfo.processIdentifier)
    if srcPid > 0 && (srcPid == selfPid || ignorePids.contains(srcPid)) {
        return true
    }
    if hasSessionEventMarker && cg.getIntegerValueField(.eventSourceUserData) == flowEventMarker {
        return true
    }
    return false
}
private let pointerJitterThresholdPt: CGFloat = 6.0
private let escKeyCode: Int64 = 53
private let guideWidth: CGFloat = 420
private let barHeight: CGFloat = 44
private let guideMarginTop: CGFloat = 12
private let maxVisibleSteps = 6
private let tickInterval: TimeInterval = 1.0 / 60.0
private let mouseTakeoverWindow: TimeInterval = 0.30
private let mouseDragTakeoverDistance: CGFloat = 120.0
private let takeoverGraceSec: TimeInterval = 1.8
private let doneAutoHideSec: TimeInterval = 5.0
private let failedAutoHideSec: TimeInterval = 7.5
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

private func parseColor(_ value: Any?, fallback: NSColor = cyanBright) -> NSColor {
    guard let raw = value as? String else { return fallback }
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    switch trimmed {
    case "cyan", "blue": return cyanBright
    case "amber", "yellow", "orange": return amberPrimary
    case "emerald", "green": return emeraldGood
    case "red", "crimson": return crimsonStop
    default: break
    }
    let hexStr = trimmed.hasPrefix("#") ? String(trimmed.dropFirst()) : trimmed
    guard hexStr.count == 6, let rgb = UInt32(hexStr, radix: 16) else { return fallback }
    return hexColor(rgb)
}

private struct AnnotationItem {
    let id: String
    let kind: String // "ring" | "box" | "arrow" | "callout" | "spotlight"
    let x: CGFloat
    let y: CGFloat
    let x2: CGFloat
    let y2: CGFloat
    let rect: CGRect?
    let label: String
    let stepNum: Int?
    let color: NSColor
    let expiresAt: TimeInterval?

    func targetRectTopLeft() -> CGRect {
        if let r = rect {
            return r
        }
        if kind == "arrow" {
            let minX = min(x, x2)
            let minY = min(y, y2)
            return CGRect(x: minX, y: minY, width: max(24, abs(x2 - x)), height: max(24, abs(y2 - y)))
        }
        return CGRect(x: x - 24, y: y - 18, width: 48, height: 36)
    }
}

private struct PendingRequest {
    let id: String
    let kind: String // "approval" | "question"
    let title: String
    let detail: String
    let targetX: CGFloat?
    let targetY: CGFloat?
    let targetRect: CGRect?
    let handOnly: Bool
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
    var ignorePidsProvider: () -> Set<Int64> = { [] }
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }

    override func sendEvent(_ event: NSEvent) {
        if shouldIgnoreSyntheticEvent(event, ignorePids: ignorePidsProvider()) {
            return
        }
        super.sendEvent(event)
    }
}

private final class CommandBarPanel: NSPanel {
    var allowKey = false
    var ignorePidsProvider: () -> Set<Int64> = { [] }
    var isInputFocusedProvider: () -> Bool = { false }
    var onDragStateChanged: ((Bool) -> Void)?
    var onUserMoved: ((CGFloat, CGFloat) -> Void)?
    var onTopBarClick: (() -> Void)?

    private var dragTracking = false
    private var dragMoved = false
    private var dragStartedInTopBar = false
    private var dragStartScreen: CGPoint = .zero
    private var dragStartOrigin: CGPoint = .zero
    private let dragSlopPt: CGFloat = 5.0

    override var canBecomeKey: Bool { allowKey }
    override var canBecomeMain: Bool { false }

    func cancelDrag() {
        let wasTracking = dragTracking || dragMoved
        dragTracking = false
        dragMoved = false
        dragStartedInTopBar = false
        if wasTracking {
            onDragStateChanged?(false)
        }
    }

    private func isInteractiveButton(at pointInWindow: CGPoint) -> Bool {
        guard let root = contentView else { return false }
        var view = root.hitTest(pointInWindow)
        while let v = view {
            if let btn = v as? NSButton, btn.isEnabled, !btn.isHidden {
                return true
            }
            view = v.superview
        }
        return false
    }

    private func isInsideActiveTextField(at pointInWindow: CGPoint) -> Bool {
        guard isInputFocusedProvider(), let root = contentView else { return false }
        var view = root.hitTest(pointInWindow)
        while let v = view {
            if v is NSTextField || v is NSTextView {
                return true
            }
            view = v.superview
        }
        return false
    }

    private func clampOriginToScreens(_ origin: CGPoint) -> CGPoint {
        let screens = NSScreen.screens
        guard !screens.isEmpty else { return origin }
        let testFrame = NSRect(origin: origin, size: frame.size)
        let center = CGPoint(x: testFrame.midX, y: testFrame.midY)
        let targetScreen = screens.first(where: { $0.frame.contains(center) }) ?? NSScreen.main ?? screens[0]
        let vis = targetScreen.visibleFrame
        let clampedX = max(vis.minX + 4, min(origin.x, vis.maxX - frame.width - 4))
        let clampedY = max(vis.minY + 4, min(origin.y, vis.maxY - frame.height - 4))
        return CGPoint(x: clampedX, y: clampedY)
    }

    override func sendEvent(_ event: NSEvent) {
        if shouldIgnoreSyntheticEvent(event, ignorePids: ignorePidsProvider()) {
            return
        }
        switch event.type {
        case .leftMouseDown:
            let pt = event.locationInWindow
            if !isInteractiveButton(at: pt) && !isInsideActiveTextField(at: pt) {
                dragTracking = true
                dragMoved = false
                dragStartedInTopBar = pt.y >= (frame.height - barHeight)
                dragStartScreen = NSEvent.mouseLocation
                dragStartOrigin = frame.origin
                onDragStateChanged?(true)
                return
            }
        case .leftMouseDragged:
            if dragTracking {
                let now = NSEvent.mouseLocation
                let dx = now.x - dragStartScreen.x
                let dy = now.y - dragStartScreen.y
                if !dragMoved && hypot(dx, dy) >= dragSlopPt {
                    dragMoved = true
                }
                if dragMoved {
                    let next = clampOriginToScreens(CGPoint(x: dragStartOrigin.x + dx, y: dragStartOrigin.y + dy))
                    setFrameOrigin(next)
                    onUserMoved?(next.x, next.y + frame.height)
                }
                return
            }
        case .leftMouseUp:
            if dragTracking {
                let wasDrag = dragMoved
                let wasTopBar = dragStartedInTopBar
                dragTracking = false
                dragMoved = false
                dragStartedInTopBar = false
                onDragStateChanged?(false)
                if !wasDrag && wasTopBar {
                    onTopBarClick?()
                }
                return
            }
        default:
            break
        }
        super.sendEvent(event)
    }
}

private final class CommandInputField: NSTextField {
    var onRequestFocus: (() -> Void)?

    override func mouseDown(with event: NSEvent) {
        onRequestFocus?()
        super.mouseDown(with: event)
    }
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
    var annotations: [AnnotationItem] = []
    var hoveredAnnotationID: String?
    var previewTargetPoint: CGPoint?
    var previewTargetRect: CGRect?
    var previewTargetLabel: String = ""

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
        annotations.removeAll { item in
            if let exp = item.expiresAt {
                return now >= exp
            }
            return false
        }
    }

    func annotationHitTest(topLeftPoint: CGPoint) -> (item: AnnotationItem, isDismiss: Bool)? {
        let band: CGFloat = 12.0
        for item in annotations.reversed() {
            let r = item.targetRectTopLeft()
            let dismissRect = CGRect(x: r.maxX - 8, y: r.minY - 8, width: 18, height: 18)
            if hoveredAnnotationID == item.id && dismissRect.contains(topLeftPoint) {
                return (item: item, isDismiss: true)
            }
            let outer = r.insetBy(dx: -band, dy: -band)
            if !outer.contains(topLeftPoint) {
                continue
            }
            if item.kind == "box" || item.kind == "ring" {
                let inner = r.insetBy(dx: band, dy: band)
                if inner.width > 0 && inner.height > 0 && inner.contains(topLeftPoint) {
                    continue
                }
                return (item: item, isDismiss: false)
            }
            if item.kind == "callout" || item.kind == "spotlight" || item.kind == "arrow" {
                return (item: item, isDismiss: false)
            }
        }
        return nil
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        let hasPreview = (previewTargetPoint != nil || previewTargetRect != nil)
        let hasStandalone = !numberBadges.isEmpty || highlight != nil || !annotations.isEmpty || hasPreview
        guard (active || hasStandalone), let ctx = NSGraphicsContext.current?.cgContext else { return }
        let now = ProcessInfo.processInfo.systemUptime

        if active && showGlow {
            drawEdgeGlow(ctx: ctx, now: now)
        }
        drawAnnotations(ctx: ctx, now: now)
        drawPreviewTarget(ctx: ctx, now: now)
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

    private func drawAnnotations(ctx: CGContext, now: TimeInterval) {
        guard !annotations.isEmpty else { return }
        let pulse = CGFloat(0.80 + 0.20 * (0.5 + 0.5 * sin(now * 4.0)))
        for item in annotations {
            switch item.kind {
            case "spotlight":
                drawAnnotationSpotlight(ctx: ctx, item: item)
            case "arrow":
                drawAnnotationArrow(ctx: ctx, item: item, pulse: pulse)
            case "callout":
                drawAnnotationCallout(ctx: ctx, item: item)
            default:
                drawAnnotationBoxOrRing(ctx: ctx, item: item, pulse: pulse)
            }
        }
    }

    private func drawAnnotationSpotlight(ctx: CGContext, item: AnnotationItem) {
        let cutout = convertTopLeftRect(item.targetRectTopLeft()).insetBy(dx: -6, dy: -6)
        let path = CGMutablePath()
        path.addRect(bounds)
        let radius = min(12, min(cutout.width, cutout.height) / 3)
        path.addRoundedRect(in: cutout, cornerWidth: radius, cornerHeight: radius)
        ctx.saveGState()
        ctx.addPath(path)
        ctx.setFillColor(NSColor.black.withAlphaComponent(0.32).cgColor)
        ctx.fillPath(using: .evenOdd)

        let ringPath = CGPath(roundedRect: cutout, cornerWidth: radius, cornerHeight: radius, transform: nil)
        ctx.addPath(ringPath)
        ctx.setStrokeColor(item.color.withAlphaComponent(0.92).cgColor)
        ctx.setLineWidth(2.2)
        ctx.strokePath()
        ctx.restoreGState()

        if let num = item.stepNum {
            drawAnnotationStepBadge(ctx: ctx, num: num, origin: CGPoint(x: cutout.minX - 6, y: cutout.maxY - 12), color: item.color)
        }
        if !item.label.isEmpty {
            drawObstacleAvoidingCallout(ctx: ctx, target: cutout, label: item.label, stepNum: nil, color: item.color)
        }
    }

    private func drawAnnotationBoxOrRing(ctx: CGContext, item: AnnotationItem, pulse: CGFloat) {
        let viewRect: CGRect
        let corner: CGFloat
        if let r = item.rect {
            viewRect = convertTopLeftRect(r).insetBy(dx: -4, dy: -4)
            corner = item.kind == "ring" ? min(viewRect.width, viewRect.height) / 2.0 : min(10, min(viewRect.width, viewRect.height) / 3.0)
        } else if item.kind == "ring" {
            let center = convertTopLeftPoint(CGPoint(x: item.x, y: item.y))
            viewRect = CGRect(x: center.x - 24, y: center.y - 24, width: 48, height: 48)
            corner = 24
        } else {
            let center = convertTopLeftPoint(CGPoint(x: item.x, y: item.y))
            viewRect = CGRect(x: center.x - 28, y: center.y - 18, width: 56, height: 36)
            corner = 8
        }
        let path = CGPath(roundedRect: viewRect, cornerWidth: corner, cornerHeight: corner, transform: nil)
        ctx.saveGState()
        ctx.setShadow(offset: .zero, blur: 8, color: item.color.withAlphaComponent(0.45 * pulse).cgColor)
        ctx.addPath(path)
        ctx.setStrokeColor(item.color.withAlphaComponent(0.95).cgColor)
        ctx.setLineWidth(2.6)
        ctx.strokePath()
        ctx.restoreGState()

        if let num = item.stepNum {
            drawAnnotationStepBadge(ctx: ctx, num: num, origin: CGPoint(x: viewRect.minX - 6, y: viewRect.maxY - 12), color: item.color)
        }
        if hoveredAnnotationID == item.id {
            drawDismissBadge(ctx: ctx, origin: CGPoint(x: viewRect.maxX - 9, y: viewRect.maxY - 9))
        }
        if !item.label.isEmpty {
            drawObstacleAvoidingCallout(ctx: ctx, target: viewRect, label: item.label, stepNum: nil, color: item.color)
        }
    }

    private func drawAnnotationArrow(ctx: CGContext, item: AnnotationItem, pulse: CGFloat) {
        let start = convertTopLeftPoint(CGPoint(x: item.x, y: item.y))
        let end = convertTopLeftPoint(CGPoint(x: item.x2, y: item.y2))
        let dx = end.x - start.x
        let dy = end.y - start.y
        let len = max(1.0, hypot(dx, dy))
        let mid = CGPoint(x: (start.x + end.x) / 2.0, y: (start.y + end.y) / 2.0)
        let curveOffset = min(48.0, len * 0.22)
        let nx = -dy / len
        let ny = dx / len
        let ctrl = CGPoint(x: mid.x + nx * curveOffset, y: mid.y + ny * curveOffset)

        ctx.saveGState()
        ctx.setShadow(offset: .zero, blur: 6, color: item.color.withAlphaComponent(0.45 * pulse).cgColor)
        ctx.beginPath()
        ctx.move(to: start)
        ctx.addQuadCurve(to: end, control: ctrl)
        ctx.setStrokeColor(item.color.withAlphaComponent(0.95).cgColor)
        ctx.setLineWidth(3.0)
        ctx.setLineCap(.round)
        ctx.strokePath()

        let tx = end.x - ctrl.x
        let ty = end.y - ctrl.y
        let angle = atan2(ty, tx)
        let headLen: CGFloat = 12.0
        let spread: CGFloat = 0.48
        let p1 = CGPoint(x: end.x - headLen * cos(angle - spread), y: end.y - headLen * sin(angle - spread))
        let p2 = CGPoint(x: end.x - headLen * cos(angle + spread), y: end.y - headLen * sin(angle + spread))
        ctx.beginPath()
        ctx.move(to: end)
        ctx.addLine(to: p1)
        ctx.addLine(to: p2)
        ctx.closePath()
        ctx.setFillColor(item.color.withAlphaComponent(0.98).cgColor)
        ctx.fillPath()
        ctx.restoreGState()

        if let num = item.stepNum {
            drawAnnotationStepBadge(ctx: ctx, num: num, origin: CGPoint(x: start.x - 10, y: start.y - 10), color: item.color)
        }
        if !item.label.isEmpty {
            let anchorRect = CGRect(x: min(start.x, end.x), y: min(start.y, end.y), width: max(12, abs(dx)), height: max(12, abs(dy)))
            drawObstacleAvoidingCallout(ctx: ctx, target: anchorRect, label: item.label, stepNum: nil, color: item.color)
        }
    }

    private func drawAnnotationCallout(ctx: CGContext, item: AnnotationItem) {
        let target: CGRect
        if let r = item.rect {
            target = convertTopLeftRect(r)
        } else {
            let pt = convertTopLeftPoint(CGPoint(x: item.x, y: item.y))
            target = CGRect(x: pt.x - 4, y: pt.y - 4, width: 8, height: 8)
        }
        let text = item.label.isEmpty ? "Look here" : item.label
        drawObstacleAvoidingCallout(ctx: ctx, target: target, label: text, stepNum: item.stepNum, color: item.color)
    }

    private func drawObstacleAvoidingCallout(ctx: CGContext, target: CGRect, label: String, stepNum: Int?, color: NSColor) {
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 12.0, weight: .semibold),
            .foregroundColor: textPrimary,
        ]
        let display = stepNum != nil ? "\(stepNum!). \(label)" : label
        let nsText = display as NSString
        let tSize = nsText.size(withAttributes: attrs)
        let padX: CGFloat = 10
        let padY: CGFloat = 5
        let w = min(260, tSize.width + padX * 2)
        let h = tSize.height + padY * 2
        let gap: CGFloat = 10.0
        let margin: CGFloat = 10.0

        let candidates: [CGPoint] = [
            CGPoint(x: target.midX - w / 2.0, y: target.minY - h - gap), // below target (AppKit y down)
            CGPoint(x: target.midX - w / 2.0, y: target.maxY + gap),     // above target
            CGPoint(x: target.maxX + gap, y: target.midY - h / 2.0),     // right
            CGPoint(x: target.minX - w - gap, y: target.midY - h / 2.0), // left
        ]

        let safeBounds = bounds.insetBy(dx: margin, dy: margin)
        var chosen = candidates[0]
        var found = false
        for origin in candidates {
            let rect = CGRect(x: origin.x, y: origin.y, width: w, height: h)
            if safeBounds.contains(rect) && !rect.intersects(target) {
                chosen = origin
                found = true
                break
            }
        }
        if !found {
            chosen = CGPoint(
                x: max(safeBounds.minX, min(candidates[0].x, safeBounds.maxX - w)),
                y: max(safeBounds.minY, min(candidates[0].y, safeBounds.maxY - h))
            )
        }

        let pill = CGRect(x: chosen.x, y: chosen.y, width: w, height: h)
        let path = CGPath(roundedRect: pill, cornerWidth: h / 2.0, cornerHeight: h / 2.0, transform: nil)
        ctx.saveGState()
        ctx.setShadow(offset: CGSize(width: 0, height: -2), blur: 10, color: NSColor.black.withAlphaComponent(0.45).cgColor)
        ctx.addPath(path)
        ctx.setFillColor(hexColor(0x0F172A, alpha: 0.94).cgColor)
        ctx.fillPath()
        ctx.setShadow(offset: .zero, blur: 0, color: nil)
        ctx.addPath(path)
        ctx.setStrokeColor(color.withAlphaComponent(0.88).cgColor)
        ctx.setLineWidth(1.3)
        ctx.strokePath()
        ctx.restoreGState()

        nsText.draw(
            with: CGRect(x: pill.minX + padX, y: pill.minY + padY, width: w - padX * 2, height: tSize.height),
            options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine],
            attributes: attrs
        )
    }

    private func drawAnnotationStepBadge(ctx: CGContext, num: Int, origin: CGPoint, color: NSColor) {
        let size: CGFloat = 20.0
        let rect = CGRect(x: origin.x, y: origin.y, width: size, height: size)
        ctx.saveGState()
        ctx.addEllipse(in: rect)
        ctx.setFillColor(color.cgColor)
        ctx.fillPath()
        ctx.addEllipse(in: rect)
        ctx.setStrokeColor(hexColor(0x0F172A).cgColor)
        ctx.setLineWidth(1.5)
        ctx.strokePath()
        ctx.restoreGState()

        let text = "\(num)" as NSString
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedDigitSystemFont(ofSize: 11.0, weight: .bold),
            .foregroundColor: hexColor(0x0B1020),
        ]
        let tSize = text.size(withAttributes: attrs)
        text.draw(
            at: NSPoint(x: rect.midX - tSize.width / 2.0, y: rect.midY - tSize.height / 2.0),
            withAttributes: attrs
        )
    }

    private func drawDismissBadge(ctx: CGContext, origin: CGPoint) {
        let size: CGFloat = 18.0
        let rect = CGRect(x: origin.x, y: origin.y, width: size, height: size)
        ctx.saveGState()
        ctx.addEllipse(in: rect)
        ctx.setFillColor(crimsonStop.withAlphaComponent(0.92).cgColor)
        ctx.fillPath()
        ctx.restoreGState()

        let text = "×" as NSString
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 12.0, weight: .bold),
            .foregroundColor: NSColor.white,
        ]
        let tSize = text.size(withAttributes: attrs)
        text.draw(
            at: NSPoint(x: rect.midX - tSize.width / 2.0, y: rect.midY - tSize.height / 2.0),
            withAttributes: attrs
        )
    }

    private func drawPreviewTarget(ctx: CGContext, now: TimeInterval) {
        let viewRect: CGRect
        if let r = previewTargetRect {
            viewRect = convertTopLeftRect(r).insetBy(dx: -5, dy: -5)
        } else if let pt = previewTargetPoint {
            let center = convertTopLeftPoint(pt)
            viewRect = CGRect(x: center.x - 22, y: center.y - 22, width: 44, height: 44)
        } else {
            return
        }
        let pulse = CGFloat(0.65 + 0.35 * (0.5 + 0.5 * sin(now * 5.0)))
        let radius = previewTargetRect != nil ? min(10, min(viewRect.width, viewRect.height) / 3) : 22
        let path = CGPath(roundedRect: viewRect, cornerWidth: radius, cornerHeight: radius, transform: nil)
        ctx.saveGState()
        ctx.addPath(path)
        ctx.setFillColor(amberPrimary.withAlphaComponent(0.14 * pulse).cgColor)
        ctx.fillPath()
        ctx.addPath(path)
        ctx.setStrokeColor(amberPrimary.withAlphaComponent(0.95).cgColor)
        ctx.setLineWidth(2.4)
        ctx.setLineDash(phase: 0, lengths: [6, 4])
        ctx.strokePath()
        ctx.restoreGState()

        let lbl = previewTargetLabel.isEmpty ? "Click here" : previewTargetLabel
        drawObstacleAvoidingCallout(ctx: ctx, target: viewRect, label: lbl, stepNum: nil, color: amberPrimary)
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

// MARK: - Top-Center Floating Command Bar View

private final class GuideCardView: NSView, NSTextFieldDelegate {
    private let effectView = NSVisualEffectView()
    private let backdropView = NSView()
    private let statusDot = NSView()
    private let displayLabel = NSTextField(labelWithString: "")
    private let inputField = CommandInputField()
    private let timerLabel = NSTextField(labelWithString: "0:00")
    private let micButton = HUDButton(
        title: "Mic",
        fill: hexColor(0x334155, alpha: 0.45),
        hoverFill: hexColor(0x475569, alpha: 0.62),
        stroke: hexColor(0x94A3B8, alpha: 0.45),
        labelColor: hexColor(0xE2E8F0)
    )
    private let stopButton = HUDButton(
        title: "Stop",
        fill: hexColor(0xEF4444, alpha: 0.24),
        hoverFill: hexColor(0xEF4444, alpha: 0.40),
        stroke: hexColor(0xF87171, alpha: 0.65),
        labelColor: hexColor(0xFEE2E2)
    )
    private let resumeButton = HUDButton(
        title: "Carry on",
        fill: hexColor(0x10B981, alpha: 0.28),
        hoverFill: hexColor(0x10B981, alpha: 0.44),
        stroke: hexColor(0x34D399, alpha: 0.72),
        labelColor: hexColor(0xD1FAE5)
    )
    private let endButton = HUDButton(
        title: "End",
        fill: hexColor(0x64748B, alpha: 0.28),
        hoverFill: hexColor(0x64748B, alpha: 0.44),
        stroke: hexColor(0x94A3B8, alpha: 0.60),
        labelColor: hexColor(0xF1F5F9)
    )
    private let dividerTop = NSView()
    private let replyLabel = NSTextField(wrappingLabelWithString: "")
    private let approvalTitleLabel = NSTextField(labelWithString: "")
    private let approvalDetailLabel = NSTextField(wrappingLabelWithString: "")
    private let handOnlyHintLabel = NSTextField(labelWithString: "Click Allow to confirm")
    private let allowButton = HUDButton(
        title: "Allow",
        fill: hexColor(0x10B981, alpha: 0.30),
        hoverFill: hexColor(0x10B981, alpha: 0.48),
        stroke: hexColor(0x34D399, alpha: 0.75),
        labelColor: hexColor(0xECFDF5)
    )
    private let allowAllButton = HUDButton(
        title: "Allow all",
        fill: hexColor(0x0EA5E9, alpha: 0.24),
        hoverFill: hexColor(0x0EA5E9, alpha: 0.40),
        stroke: hexColor(0x38BDF8, alpha: 0.62),
        labelColor: hexColor(0xE0F2FE)
    )
    private let denyButton = HUDButton(
        title: "Deny",
        fill: hexColor(0xEF4444, alpha: 0.24),
        hoverFill: hexColor(0xEF4444, alpha: 0.40),
        stroke: hexColor(0xF87171, alpha: 0.65),
        labelColor: hexColor(0xFEE2E2)
    )
    private let stepsContainer = NSView()
    private let dividerBottom = NSView()
    private let actionLabel = NSTextField(labelWithString: "")
    private let hintLabel = NSTextField(labelWithString: "Esc to stop")

    var onStop: (() -> Void)?
    var onSteer: (() -> Void)?
    var onResume: (() -> Void)?
    var onEndVoice: (() -> Void)?
    var onSubmit: ((String) -> Void)?
    var onMicToggle: (() -> Void)?
    var onApprove: (() -> Void)?
    var onApproveAll: (() -> Void)?
    var onDeny: (() -> Void)?
    var onRequestInputFocus: (() -> Void)?
    var onResignInputFocus: (() -> Void)?

    private var accentColor = cyanPrimary
    private var stepRowViews: [NSView] = []
    private var currentStatus = "running"
    private var isEditing = false
    private var lastElapsedText = ""
    private var lastRenderedSignature = ""
    private var currentPendingId = ""
    private var approvalShownAt: TimeInterval = 0
    private let armedClickGuardSec: TimeInterval = 0.35

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.cornerRadius = 18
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

        displayLabel.font = NSFont.systemFont(ofSize: 12.5, weight: .medium)
        displayLabel.textColor = textPrimary
        displayLabel.lineBreakMode = .byTruncatingTail
        displayLabel.maximumNumberOfLines = 1
        addSubview(displayLabel)

        inputField.isBordered = false
        inputField.isBezeled = false
        inputField.drawsBackground = false
        inputField.backgroundColor = .clear
        if let cell = inputField.cell as? NSTextFieldCell {
            cell.drawsBackground = false
            cell.backgroundColor = .clear
            cell.isScrollable = true
        }
        inputField.appearance = NSAppearance(named: .darkAqua)
        inputField.focusRingType = .none
        inputField.font = NSFont.systemFont(ofSize: 12.5, weight: .medium)
        inputField.textColor = textPrimary
        inputField.isEditable = true
        inputField.isSelectable = true
        inputField.isHidden = true
        inputField.placeholderAttributedString = NSAttributedString(
            string: "Ask or type a task…",
            attributes: [
                .foregroundColor: textMuted,
                .font: NSFont.systemFont(ofSize: 12.5, weight: .regular),
            ]
        )
        inputField.lineBreakMode = .byTruncatingTail
        inputField.delegate = self
        inputField.onRequestFocus = { [weak self] in
            self?.beginEditing()
        }
        addSubview(inputField)

        timerLabel.font = NSFont.monospacedDigitSystemFont(ofSize: 10.5, weight: .medium)
        timerLabel.textColor = textSecondary
        timerLabel.alignment = .right
        addSubview(timerLabel)

        micButton.target = self
        micButton.action = #selector(micTapped)
        addSubview(micButton)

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

        dividerTop.wantsLayer = true
        dividerTop.layer?.backgroundColor = NSColor.white.withAlphaComponent(0.08).cgColor
        addSubview(dividerTop)

        replyLabel.font = NSFont.systemFont(ofSize: 12.0, weight: .regular)
        replyLabel.textColor = textPrimary
        replyLabel.maximumNumberOfLines = 4
        replyLabel.lineBreakMode = .byWordWrapping
        addSubview(replyLabel)

        approvalTitleLabel.font = NSFont.systemFont(ofSize: 12.0, weight: .semibold)
        approvalTitleLabel.textColor = hexColor(0xFDE68A)
        approvalTitleLabel.lineBreakMode = .byTruncatingTail
        addSubview(approvalTitleLabel)

        approvalDetailLabel.font = NSFont.systemFont(ofSize: 11.5, weight: .regular)
        approvalDetailLabel.textColor = textSecondary
        approvalDetailLabel.maximumNumberOfLines = 3
        approvalDetailLabel.lineBreakMode = .byWordWrapping
        addSubview(approvalDetailLabel)

        handOnlyHintLabel.font = NSFont.systemFont(ofSize: 10.0, weight: .medium)
        handOnlyHintLabel.textColor = hexColor(0xFCD34D)
        handOnlyHintLabel.isHidden = true
        addSubview(handOnlyHintLabel)

        allowButton.target = self
        allowButton.action = #selector(allowTapped)
        addSubview(allowButton)

        allowAllButton.target = self
        allowAllButton.action = #selector(allowAllTapped)
        addSubview(allowAllButton)

        denyButton.target = self
        denyButton.action = #selector(denyTapped)
        addSubview(denyButton)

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

    var isInputFocused: Bool { isEditing }
    var commandField: NSTextField { inputField }

    @objc private func stopTapped() { onStop?() }
    @objc private func resumeTapped() { onResume?() }
    @objc private func endTapped() { onEndVoice?() }
    @objc private func micTapped() { onMicToggle?() }
    @objc private func allowTapped() {
        let now = ProcessInfo.processInfo.systemUptime
        if approvalShownAt > 0 && (now - approvalShownAt) < armedClickGuardSec {
            return
        }
        onApprove?()
    }
    @objc private func allowAllTapped() {
        let now = ProcessInfo.processInfo.systemUptime
        if approvalShownAt > 0 && (now - approvalShownAt) < armedClickGuardSec {
            return
        }
        onApproveAll?()
    }
    @objc private func denyTapped() { onDeny?() }

    func beginEditing() {
        isEditing = true
        displayLabel.isHidden = true
        inputField.isHidden = false
        onRequestInputFocus?()
    }

    override func mouseDown(with event: NSEvent) {
        super.mouseDown(with: event)
    }

    func controlTextDidEndEditing(_ obj: Notification) {
        isEditing = false
        inputField.isHidden = true
        displayLabel.isHidden = false
        onResignInputFocus?()
    }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy commandSelector: Selector) -> Bool {
        if commandSelector == #selector(NSResponder.insertNewline(_:)) {
            let trimmed = inputField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            isEditing = false
            inputField.stringValue = ""
            inputField.isHidden = true
            displayLabel.isHidden = false
            onResignInputFocus?()
            if !trimmed.isEmpty {
                onSubmit?(trimmed)
            }
            return true
        }
        if commandSelector == #selector(NSResponder.cancelOperation(_:)) {
            isEditing = false
            inputField.stringValue = ""
            inputField.isHidden = true
            displayLabel.isHidden = false
            onResignInputFocus?()
            return true
        }
        return false
    }

    func updatePulse(now: TimeInterval) {
        let p = 0.5 + 0.5 * sin(now * (2.0 * Double.pi / 1.4))
        statusDot.layer?.opacity = Float(0.55 + 0.45 * p)
    }

    func updateTimerOnly(_ elapsedText: String) {
        if elapsedText != lastElapsedText {
            lastElapsedText = elapsedText
            timerLabel.stringValue = elapsedText
        }
    }

    private func measureWrappedHeight(_ text: String, font: NSFont, width: CGFloat, maxLines: Int) -> CGFloat {
        guard !text.isEmpty, width > 10 else { return 0 }
        let lineH = ceil(font.ascender - font.descender + font.leading)
        let rect = (text as NSString).boundingRect(
            with: NSSize(width: width, height: CGFloat(maxLines) * lineH + 4),
            options: [.usesLineFragmentOrigin, .usesFontLeading],
            attributes: [.font: font]
        )
        return min(CGFloat(maxLines) * lineH + 4, max(lineH + 2, ceil(rect.height) + 2))
    }

    func update(
        status: String,
        query: String,
        model: String,
        elapsedText: String,
        actionText: String,
        summaryText: String,
        summaryIsError: Bool,
        steps: [StepItem],
        pendingRequest: PendingRequest?,
        micActive: Bool
    ) -> CGFloat {
        currentStatus = status
        let isListening = status == "listening"
        let isDone = status == "done"
        let isFailed = status == "failed"
        let isPaused = status == "paused"
        let isAwaiting = status == "awaiting_input"
        let isRunning = status == "running" || status == "planning"

        accentColor = isFailed
            ? crimsonStop
            : ((isAwaiting || isPaused) ? amberPrimary : (isDone || isListening ? emeraldGood : cyanPrimary))
        layer?.borderColor = accentColor.withAlphaComponent(isFailed ? 0.70 : 0.52).cgColor
        statusDot.layer?.backgroundColor = (
            isFailed ? crimsonStop : ((isAwaiting || isPaused) ? amberPrimary : (isDone || isListening ? emeraldGood : cyanBright))
        ).cgColor
        actionLabel.textColor = isFailed ? hexColor(0xFCA5A5) : ((isAwaiting || isPaused) ? amberPrimary : (isDone ? emeraldGood : hexColor(0x7DD3FC)))

        micButton.title = micActive ? "● Live" : "Mic"
        micButton.fillColor = micActive ? hexColor(0x10B981, alpha: 0.28) : hexColor(0x334155, alpha: 0.45)
        micButton.hoverFillColor = micActive ? hexColor(0x10B981, alpha: 0.44) : hexColor(0x475569, alpha: 0.62)
        micButton.strokeColor = micActive ? hexColor(0x34D399, alpha: 0.72) : hexColor(0x94A3B8, alpha: 0.45)
        micButton.labelColor = micActive ? hexColor(0xD1FAE5) : hexColor(0xE2E8F0)
        micButton.needsDisplay = true

        if !isEditing {
            let displayVal: String
            let placeholder: String
            if isListening {
                displayVal = query
                placeholder = "Listening… or type a task"
            } else if isAwaiting && pendingRequest?.kind == "question" {
                displayVal = ""
                placeholder = "Type your reply or speak…"
            } else if isRunning {
                displayVal = query
                placeholder = "Type to steer…"
            } else if isPaused {
                displayVal = query
                placeholder = "Type to redirect…"
            } else {
                displayVal = ""
                placeholder = "Ask or type a task…"
            }
            displayLabel.isHidden = false
            inputField.isHidden = true
            displayLabel.stringValue = displayVal.isEmpty ? placeholder : displayVal
            displayLabel.textColor = displayVal.isEmpty ? textMuted : textPrimary
            displayLabel.font = NSFont.systemFont(ofSize: 12.5, weight: displayVal.isEmpty ? .regular : .medium)
            inputField.stringValue = ""
            inputField.placeholderAttributedString = NSAttributedString(
                string: placeholder,
                attributes: [
                    .foregroundColor: textMuted,
                    .font: NSFont.systemFont(ofSize: 12.5, weight: .regular),
                ]
            )
        } else {
            displayLabel.isHidden = true
            inputField.isHidden = false
        }

        let padX: CGFloat = 13
        let contentW = guideWidth - padX * 2

        // Reset optional sheet views
        dividerTop.isHidden = true
        replyLabel.isHidden = true
        approvalTitleLabel.isHidden = true
        approvalDetailLabel.isHidden = true
        handOnlyHintLabel.isHidden = true
        allowButton.isHidden = true
        allowAllButton.isHidden = true
        denyButton.isHidden = true
        stepsContainer.isHidden = true
        dividerBottom.isHidden = true
        actionLabel.isHidden = true
        hintLabel.isHidden = true

        // Top bar right-hand controls
        micButton.isHidden = false
        stopButton.isHidden = !(isRunning || isPaused || isAwaiting)
        resumeButton.isHidden = !isPaused
        endButton.isHidden = !(isListening || isDone || isFailed)
        endButton.title = isListening ? "End" : "Dismiss"
        endButton.needsDisplay = true
        timerLabel.isHidden = !isRunning
        lastElapsedText = elapsedText
        timerLabel.stringValue = elapsedText

        // Measure drop-down sheet height
        var sheetH: CGFloat = 0
        let showApproval = isAwaiting && pendingRequest != nil
        let showReply = !showApproval && (isDone || isFailed || (isListening && !summaryText.isEmpty) || (isPaused && !summaryText.isEmpty))
        let showChecklist = isRunning

        var replyH: CGFloat = 0
        var apTitleH: CGFloat = 0
        var apDetailH: CGFloat = 0
        var stepsH: CGFloat = 0
        let rowH: CGFloat = 20

        if showApproval, let req = pendingRequest {
            if req.id != currentPendingId {
                currentPendingId = req.id
                approvalShownAt = ProcessInfo.processInfo.systemUptime
            }
            let isQuestion = req.kind == "question"
            let showHandHint = (!isQuestion && req.handOnly)
            dividerTop.isHidden = false
            approvalTitleLabel.isHidden = false
            approvalDetailLabel.isHidden = false
            handOnlyHintLabel.isHidden = !showHandHint
            approvalTitleLabel.stringValue = req.title.isEmpty ? (isQuestion ? "NOCA needs your reply" : "Approval needed") : req.title
            approvalDetailLabel.stringValue = req.detail.isEmpty ? "Confirm to proceed." : req.detail
            apTitleH = 17
            apDetailH = measureWrappedHeight(approvalDetailLabel.stringValue, font: approvalDetailLabel.font ?? NSFont.systemFont(ofSize: 11.5), width: contentW, maxLines: 3)
            let btnRowH: CGFloat = isQuestion ? 0 : 26
            let hintH: CGFloat = showHandHint ? 16 : 0
            allowButton.isHidden = isQuestion
            allowAllButton.isHidden = isQuestion
            denyButton.isHidden = isQuestion
            sheetH = 1 + 9 + apTitleH + 3 + apDetailH + hintH + (isQuestion ? 0 : 10 + btnRowH) + 12
        } else if showReply {
            currentPendingId = ""
            approvalShownAt = 0
            dividerTop.isHidden = false
            replyLabel.isHidden = false
            let prefix = isFailed || summaryIsError ? "✕ " : (isPaused ? "⏸ " : "")
            let body = summaryText.isEmpty ? (isFailed ? "Task failed." : "Done.") : summaryText
            replyLabel.stringValue = prefix + body
            replyLabel.textColor = (isFailed || summaryIsError) ? hexColor(0xFECACA) : (isPaused ? hexColor(0xFDE68A) : textPrimary)
            replyH = measureWrappedHeight(replyLabel.stringValue, font: replyLabel.font ?? NSFont.systemFont(ofSize: 12.0), width: contentW, maxLines: 4)
            sheetH = 1 + 9 + replyH + 11
        } else if showChecklist {
            currentPendingId = ""
            approvalShownAt = 0
            dividerTop.isHidden = false
            stepsContainer.isHidden = false
            dividerBottom.isHidden = false
            actionLabel.isHidden = false
            hintLabel.isHidden = false
            let visibleSteps = selectVisibleSteps(steps)
            let sig = status + "|" + visibleSteps.map { "\($0.id):\($0.status):\($0.label)" }.joined(separator: ";")
            if sig != lastRenderedSignature {
                lastRenderedSignature = sig
                rebuildStepRows(visibleSteps)
            }
            stepsH = visibleSteps.isEmpty ? 20 : CGFloat(visibleSteps.count) * rowH
            let modelSuffix = model.isEmpty ? "" : " · \(model)"
            let fallbackAct = status == "planning" ? "Planning steps…" : "Working…"
            actionLabel.stringValue = (actionText.isEmpty ? fallbackAct : actionText) + modelSuffix
            sheetH = 1 + 8 + stepsH + 8 + 1 + 7 + 18 + 10
        } else {
            currentPendingId = ""
            approvalShownAt = 0
        }

        let totalH = barHeight + sheetH
        frame = NSRect(x: 0, y: 0, width: guideWidth, height: totalH)
        effectView.frame = bounds
        backdropView.frame = bounds

        // Lay out top 44pt pill bar
        let barY = totalH - barHeight
        let midY = barY + barHeight / 2.0
        statusDot.frame = NSRect(x: padX, y: midY - 4, width: 8, height: 8)

        var rightEdge = guideWidth - padX
        let btnH: CGFloat = 22
        if !endButton.isHidden {
            let w: CGFloat = endButton.title == "Dismiss" ? 58 : 42
            endButton.frame = NSRect(x: rightEdge - w, y: midY - btnH / 2, width: w, height: btnH)
            rightEdge = endButton.frame.minX - 6
        }
        if !stopButton.isHidden {
            let w: CGFloat = 44
            stopButton.frame = NSRect(x: rightEdge - w, y: midY - btnH / 2, width: w, height: btnH)
            rightEdge = stopButton.frame.minX - 6
        }
        if !resumeButton.isHidden {
            let w: CGFloat = 66
            resumeButton.frame = NSRect(x: rightEdge - w, y: midY - btnH / 2, width: w, height: btnH)
            rightEdge = resumeButton.frame.minX - 6
        }
        let micW: CGFloat = micActive ? 54 : 38
        micButton.frame = NSRect(x: rightEdge - micW, y: midY - btnH / 2, width: micW, height: btnH)
        rightEdge = micButton.frame.minX - 6

        if !timerLabel.isHidden {
            let tw: CGFloat = 34
            timerLabel.frame = NSRect(x: rightEdge - tw, y: midY - 7.5, width: tw, height: 15)
            rightEdge = timerLabel.frame.minX - 6
        }

        let inputX = padX + 16
        let inputW = max(80, rightEdge - inputX)
        displayLabel.frame = NSRect(x: inputX, y: midY - 9, width: inputW, height: 18)
        inputField.frame = NSRect(x: inputX, y: midY - 9, width: inputW, height: 18)

        // Lay out drop-down sheet
        if sheetH > 0 {
            var y = barY - 1
            dividerTop.frame = NSRect(x: padX, y: y, width: contentW, height: 1)

            if showApproval, let req = pendingRequest {
                y -= (9 + apTitleH)
                approvalTitleLabel.frame = NSRect(x: padX, y: y, width: contentW, height: apTitleH)
                y -= (3 + apDetailH)
                approvalDetailLabel.frame = NSRect(x: padX, y: y, width: contentW, height: apDetailH)
                if req.kind != "question" && req.handOnly {
                    y -= 16
                    handOnlyHintLabel.frame = NSRect(x: padX, y: y, width: contentW, height: 14)
                }
                if req.kind != "question" {
                    y -= (10 + 24)
                    let aw: CGFloat = 60
                    let allW: CGFloat = 70
                    let dw: CGFloat = 54
                    allowButton.frame = NSRect(x: padX, y: y, width: aw, height: 24)
                    allowAllButton.frame = NSRect(x: allowButton.frame.maxX + 6, y: y, width: allW, height: 24)
                    denyButton.frame = NSRect(x: allowAllButton.frame.maxX + 6, y: y, width: dw, height: 24)
                }
            } else if showReply {
                y -= (9 + replyH)
                replyLabel.frame = NSRect(x: padX, y: y, width: contentW, height: replyH)
            } else if showChecklist {
                y -= (8 + stepsH)
                stepsContainer.frame = NSRect(x: padX, y: y, width: contentW, height: stepsH)
                var rowY = stepsH - rowH
                for row in stepRowViews {
                    row.frame = NSRect(x: 0, y: rowY, width: stepsContainer.bounds.width, height: rowH)
                    rowY -= rowH
                }
                y -= 9
                dividerBottom.frame = NSRect(x: padX, y: y, width: contentW, height: 1)
                y -= (7 + 18)
                let hintW: CGFloat = 64
                hintLabel.frame = NSRect(x: guideWidth - padX - hintW, y: y + 1, width: hintW, height: 15)
                actionLabel.frame = NSRect(x: padX, y: y + 1, width: hintLabel.frame.minX - padX - 6, height: 16)
            }
        }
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
        let width = guideWidth - 26

        if steps.isEmpty {
            let row = NSView(frame: NSRect(x: 0, y: 0, width: width, height: 20))
            let lbl = NSTextField(labelWithString: currentStatus == "planning" ? "Planning steps…" : "Executing task…")
            lbl.font = NSFont.systemFont(ofSize: 11, weight: .regular)
            lbl.textColor = textMuted
            lbl.frame = NSRect(x: 18, y: 2, width: width - 18, height: 16)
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
    var guideWatchOnly = false
    var statusProvider: () -> String = { "running" }
    var takeoverModeProvider: () -> String = { "full" }
    var isTypingProvider: () -> Bool = { false }
    var isDraggingHUDProvider: () -> Bool = { false }
    var targetWindowRectProvider: () -> CGRect = { .zero }
    var activatedAtProvider: () -> TimeInterval = { 0 }
    var pillFrameProvider: () -> CGRect = { .zero }
    var guidePanelFrame: () -> CGRect = { .zero }
    var lastActionInfo: () -> (time: TimeInterval, point: CGPoint)? = { nil }
    var activeAnnotationsProvider: () -> [AnnotationItem] = { [] }
    var onAnnotationClicked: ((String) -> Void)?
    var onTakeover: ((String, String, Int, Int, Bool) -> Void)?
    var onPause: ((String, String, Int, Int, Bool) -> Void)?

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
        // Ignore Flow's own synthetic input (matches flow_keys.swift & flow_noca_ctrl.swift)
        let srcPid = event.getIntegerValueField(.eventSourceUnixProcessID)
        let selfPid = Int64(ProcessInfo.processInfo.processIdentifier)
        let isTrustedPid = srcPid > 0 && (srcPid == selfPid || ignorePids.contains(srcPid))
        let isFlowMarker = event.getIntegerValueField(.eventSourceUserData) == flowEventMarker
        if isFlowMarker && isTrustedPid { return }
        let now = ProcessInfo.processInfo.systemUptime
        let activatedAt = activatedAtProvider()
        let elapsedMs = max(0, Int((now - activatedAt) * 1000.0))
        let frontPid = Int(NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0)
        let loc = event.location
        let activeTargetRect = targetWindowRectProvider()
        let inTargetWindow = activeTargetRect.isEmpty || activeTargetRect.insetBy(dx: -4, dy: -4).contains(loc)

        // Escape ALWAYS triggers immediate takeover regardless of source PID, mode, or grace window
        let isBackgroundAx = takeoverModeProvider() == "background_ax"
        if type == .keyDown {
            if guideWatchOnly { return }
            let keyCode = event.getIntegerValueField(.keyboardEventKeycode)
            if keyCode == escKeyCode {
                trigger("escape", detail: "keyCode=53", elapsedMs: elapsedMs, frontPid: frontPid, inTargetWindow: inTargetWindow)
                return
            }
            if isBackgroundAx { return }
            if isTypingProvider() { return }
            if srcPid != 0 { return }
            if now - activatedAt < takeoverGraceSec { return }
            if event.getIntegerValueField(.keyboardEventAutorepeat) != 0 { return }
            if modifierKeyCodes.contains(keyCode) { return }
            triggerPause("keyboard", detail: "keyCode=\(keyCode)", elapsedMs: elapsedMs, frontPid: frontPid, inTargetWindow: inTargetWindow)
            return
        }

        // Ignore all process-injected pointer events (e.g. NOCA computer_controller)
        if srcPid != 0 { return }

        if type == .leftMouseDown {
            let activeAnns = activeAnnotationsProvider()
            if !activeAnns.isEmpty {
                for ann in activeAnns.reversed() {
                    let hitRect = ann.targetRectTopLeft().insetBy(dx: -12.0, dy: -12.0)
                    if hitRect.contains(loc) {
                        onAnnotationClicked?(ann.id)
                        break
                    }
                }
            }
            if guideWatchOnly { return }
        } else if guideWatchOnly {
            return
        }

        // Ignore non-Escape pointer input during the initial grace period after launch/pill-click
        if now - activatedAt < takeoverGraceSec { return }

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
                guard !activeTargetRect.isEmpty && activeTargetRect.insetBy(dx: -4, dy: -4).contains(loc) else {
                    return
                }
            }
            triggerPause("mouse_click", detail: "click=(\(Int(loc.x)),\(Int(loc.y)))", elapsedMs: elapsedMs, frontPid: frontPid, inTargetWindow: inTargetWindow)
            return
        }

        if type == .leftMouseDragged {
            if isBackgroundAx {
                moveSamples.removeAll()
                return
            }
            if isDraggingHUDProvider() {
                moveSamples.removeAll()
                return
            }
            let primaryH = NSScreen.screens.first?.frame.height ?? 0
            let panelFrame = guidePanelFrame()
            if !panelFrame.isEmpty {
                let appKitPt = CGPoint(x: loc.x, y: primaryH - loc.y)
                if panelFrame.insetBy(dx: -12, dy: -12).contains(appKitPt) {
                    moveSamples.removeAll()
                    return
                }
            }
            guard statusProvider() == "running" else {
                moveSamples.removeAll()
                return
            }
            if let last = moveSamples.last, hypot(loc.x - last.x, loc.y - last.y) < pointerJitterThresholdPt {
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
                if totalDist >= max(pointerJitterThresholdPt, mouseDragTakeoverDistance) {
                    triggerPause("mouse_move", detail: "dist=\(Int(totalDist))pt", elapsedMs: elapsedMs, frontPid: frontPid, inTargetWindow: inTargetWindow)
                }
            }
        }
    }

    private func trigger(_ reason: String, detail: String, elapsedMs: Int, frontPid: Int, inTargetWindow: Bool) {
        stop()
        onTakeover?(reason, detail, elapsedMs, frontPid, inTargetWindow)
    }

    private func triggerPause(_ reason: String, detail: String, elapsedMs: Int, frontPid: Int, inTargetWindow: Bool) {
        stop()
        if let onPause = onPause {
            onPause(reason, detail, elapsedMs, frontPid, inTargetWindow)
        } else {
            onTakeover?(reason, detail, elapsedMs, frontPid, inTargetWindow)
        }
    }
}

// MARK: - App Controller

private final class HUDController: NSObject, NSApplicationDelegate {
    private var overlayPanel: NonActivatingPanel!
    private var overlayView: OverlayCanvasView!
    private var guidePanel: CommandBarPanel!
    private var guideView: GuideCardView!
    private var timer: Timer?
    private let takeoverMonitor = TakeoverMonitor()

    private var active = false
    private var isDucked = false
    private var status = "running"
    private var query = ""
    private var model = ""
    private var summary = ""
    private var summaryIsError = false
    private var micActive = false
    private var pendingRequest: PendingRequest?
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
    private var isDraggingHUD = false
    private var hudSharing: NSWindow.SharingType = .none
    private var userAnchor: (leftX: CGFloat, topY: CGFloat)?
    private let hudAnchorKey = "flow.noca.hud.anchor"

    private func orderOverlayFront() {
        overlayPanel.sharingType = hudSharing
        overlayPanel.orderFrontRegardless()
    }

    private func orderGuideFront() {
        guidePanel.sharingType = hudSharing
        guidePanel.orderFrontRegardless()
    }

    private func loadUserAnchor() -> (leftX: CGFloat, topY: CGFloat)? {
        guard let arr = UserDefaults.standard.array(forKey: hudAnchorKey) as? [NSNumber],
              arr.count == 2 else {
            return nil
        }
        return (CGFloat(arr[0].doubleValue), CGFloat(arr[1].doubleValue))
    }

    private func saveUserAnchor(_ leftX: CGFloat, _ topY: CGFloat) {
        userAnchor = (leftX, topY)
        UserDefaults.standard.set([Double(leftX), Double(topY)], forKey: hudAnchorKey)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let screen = NSScreen.main ?? NSScreen.screens.first
        let screenFrame = screen?.frame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let primaryH = NSScreen.screens.first?.frame.height ?? screenFrame.height

        let captureAllowed = ProcessInfo.processInfo.environment["FLOW_HUD_ALLOW_CAPTURE"] == "1"
        hudSharing = captureAllowed ? .readOnly : .none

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
        overlayPanel.sharingType = hudSharing
        overlayPanel.ignorePidsProvider = { [weak self] in
            self?.takeoverMonitor.ignorePids ?? []
        }
        overlayPanel.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.statusWindow)) + 1)
        overlayPanel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]

        overlayView = OverlayCanvasView(frame: NSRect(origin: .zero, size: screenFrame.size))
        overlayView.primaryScreenHeight = primaryH
        overlayPanel.contentView = overlayView

        guidePanel = CommandBarPanel(
            contentRect: NSRect(x: 0, y: 0, width: guideWidth, height: barHeight),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        guidePanel.isOpaque = false
        guidePanel.backgroundColor = .clear
        guidePanel.hasShadow = true
        guidePanel.ignoresMouseEvents = false
        guidePanel.hidesOnDeactivate = false
        guidePanel.appearance = NSAppearance(named: .darkAqua)
        guidePanel.sharingType = hudSharing
        guidePanel.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.statusWindow)) + 2)
        guidePanel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]

        guideView = GuideCardView(frame: NSRect(x: 0, y: 0, width: guideWidth, height: barHeight))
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
        guideView.onSubmit = { text in
            emitJSON(["event": "command_submitted", "text": text])
        }
        guideView.onMicToggle = {
            emitJSON(["event": "mic_toggled"])
        }
        guideView.onApprove = {
            emitJSON(["event": "approve_clicked"])
        }
        guideView.onApproveAll = {
            emitJSON(["event": "approve_all_clicked"])
        }
        guideView.onDeny = {
            emitJSON(["event": "deny_clicked"])
        }
        guideView.onRequestInputFocus = { [weak self] in
            guard let self = self else { return }
            self.guidePanel.allowKey = true
            self.guidePanel.makeKey()
            self.guidePanel.makeFirstResponder(self.guideView.commandField)
        }
        guideView.onResignInputFocus = { [weak self] in
            guard let self = self else { return }
            self.guidePanel.makeFirstResponder(nil)
            self.guidePanel.resignKey()
            self.guidePanel.allowKey = false
        }
        guidePanel.contentView = guideView
        userAnchor = loadUserAnchor()
        guidePanel.ignorePidsProvider = { [weak self] in
            self?.takeoverMonitor.ignorePids ?? []
        }
        guidePanel.isInputFocusedProvider = { [weak self] in
            self?.guideView.isInputFocused ?? false
        }
        guidePanel.onDragStateChanged = { [weak self] dragging in
            self?.isDraggingHUD = dragging
        }
        guidePanel.onUserMoved = { [weak self] leftX, topY in
            self?.saveUserAnchor(leftX, topY)
        }
        guidePanel.onTopBarClick = { [weak self] in
            self?.guideView.beginEditing()
        }

        takeoverMonitor.statusProvider = { [weak self] in
            self?.status ?? "running"
        }
        takeoverMonitor.takeoverModeProvider = { [weak self] in
            self?.takeoverMode ?? "full"
        }
        takeoverMonitor.isTypingProvider = { [weak self] in
            guard let self = self else { return false }
            return self.guidePanel.allowKey || self.guideView.isInputFocused
        }
        takeoverMonitor.isDraggingHUDProvider = { [weak self] in
            self?.isDraggingHUD ?? false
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
            guard let self = self, self.active, !self.isDucked, self.guidePanel.isVisible else { return .zero }
            return self.guidePanel.frame
        }
        takeoverMonitor.lastActionInfo = { [weak self] in
            self?.lastActionPoint
        }
        takeoverMonitor.activeAnnotationsProvider = { [weak self] in
            self?.overlayView.annotations ?? []
        }
        takeoverMonitor.onAnnotationClicked = { annID in
            emitJSON(["event": "annotation_clicked", "id": annID])
        }
        takeoverMonitor.onTakeover = { [weak self] reason, detail, elapsedMs, frontPid, inTargetWindow in
            self?.hideAll()
            emitJSON([
                "event": "takeover",
                "reason": reason,
                "detail": detail,
                "elapsed_ms": elapsedMs,
                "front_pid": frontPid,
                "in_target_window": inTargetWindow,
            ])
        }
        takeoverMonitor.onPause = { [weak self] reason, detail, elapsedMs, frontPid, inTargetWindow in
            guard let self = self else { return }
            self.status = "paused"
            self.takeoverEnabled = false
            self.isDraggingHUD = false
            self.guidePanel.cancelDrag()
            self.pendingSequence.removeAll()
            self.overlayView.active = false
            self.overlayView.showGlow = false
            self.overlayView.clearEffects()
            self.overlayPanel.orderOut(nil)
            self.doneHideAt = ProcessInfo.processInfo.systemUptime + pausedAutoHideSec
            self.layoutGuidePanel()
            self.orderGuideFront()
            emitJSON([
                "event": "paused",
                "reason": reason,
                "detail": detail,
                "elapsed_ms": elapsedMs,
                "front_pid": frontPid,
                "in_target_window": inTargetWindow,
            ])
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
        case "annotate":
            handleAnnotate(obj)
        case "clear_annotations":
            handleClearAnnotations()
        case "duck":
            let hide = (obj["hidden"] as? Bool) ?? false
            isDucked = hide
            if hide {
                isDraggingHUD = false
                guidePanel.cancelDrag()
                guidePanel.orderOut(nil)
                if hudSharing != .none {
                    overlayPanel.orderOut(nil)
                }
            } else if active {
                orderGuideFront()
                let hasPreview = (overlayView.previewTargetPoint != nil || overlayView.previewTargetRect != nil)
                let hasStandalone = !overlayView.numberBadges.isEmpty || overlayView.highlight != nil || !overlayView.annotations.isEmpty || hasPreview
                if overlayView.showGlow || hasStandalone {
                    orderOverlayFront()
                }
            }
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
        micActive = (obj["mic_active"] as? Bool) ?? (status == "listening")
        if let pr = obj["pending_request"] as? [String: Any] {
            let tx = doubleVal(pr["target_x"]).map { CGFloat($0) }
            let ty = doubleVal(pr["target_y"]).map { CGFloat($0) }
            let tRect = rectFromArray(pr["target_rect"])
            let handOnly = (pr["hand_only"] as? Bool) ?? false
            pendingRequest = PendingRequest(
                id: (pr["id"] as? String) ?? "",
                kind: (pr["kind"] as? String) ?? "approval",
                title: (pr["title"] as? String) ?? "Approval needed",
                detail: (pr["detail"] as? String) ?? "",
                targetX: tx,
                targetY: ty,
                targetRect: tRect,
                handOnly: handOnly
            )
        } else {
            pendingRequest = nil
        }
        if status == "awaiting_input", let pr = pendingRequest, (pr.targetX != nil && pr.targetY != nil) || pr.targetRect != nil {
            if let tx = pr.targetX, let ty = pr.targetY {
                overlayView.previewTargetPoint = CGPoint(x: tx, y: ty)
            } else {
                overlayView.previewTargetPoint = nil
            }
            overlayView.previewTargetRect = pr.targetRect
            overlayView.previewTargetLabel = "Click here"
        } else {
            overlayView.previewTargetPoint = nil
            overlayView.previewTargetRect = nil
            overlayView.previewTargetLabel = ""
        }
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

        let hasPreview = (overlayView.previewTargetPoint != nil || overlayView.previewTargetRect != nil)
        let hasStandalone = !overlayView.numberBadges.isEmpty || overlayView.highlight != nil || !overlayView.annotations.isEmpty || hasPreview
        layoutGuidePanel()
        if wantGlow || hasStandalone {
            orderOverlayFront()
        } else {
            overlayPanel.orderOut(nil)
        }
        if !isDucked {
            orderGuideFront()
        }
        ensureTimer()
        syncTakeoverMonitor()
        overlayView.needsDisplay = true
    }

    private func syncTakeoverMonitor() {
        if takeoverEnabled {
            takeoverMonitor.guideWatchOnly = false
            takeoverMonitor.setEnabled(true)
        } else if !overlayView.annotations.isEmpty {
            takeoverMonitor.guideWatchOnly = true
            takeoverMonitor.setEnabled(true)
        } else {
            takeoverMonitor.guideWatchOnly = false
            takeoverMonitor.setEnabled(false)
        }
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
            steps: steps,
            pendingRequest: pendingRequest,
            micActive: micActive
        )
        let screen = NSScreen.main ?? NSScreen.screens.first
        let visible = screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let primaryH = NSScreen.screens.first?.frame.height ?? visible.height
        var originX = visible.maxX - guideWidth - 16.0
        var originY = visible.maxY - height - guideMarginTop

        if let anchor = userAnchor {
            let anchorPt = CGPoint(x: anchor.leftX + guideWidth / 2.0, y: anchor.topY - height / 2.0)
            let anchorScreen = NSScreen.screens.first(where: { $0.frame.contains(anchorPt) }) ?? screen
            let aVis = anchorScreen?.visibleFrame ?? visible
            originX = max(aVis.minX + 4, min(anchor.leftX, aVis.maxX - guideWidth - 4))
            originY = max(aVis.minY + 4, min(anchor.topY - height, aVis.maxY - height - 4))
        }

        if status == "awaiting_input", let pr = pendingRequest {
            var targetAppKitRect: CGRect?
            if let r = pr.targetRect {
                let ly = primaryH - r.origin.y - r.size.height
                targetAppKitRect = CGRect(x: r.origin.x, y: ly, width: r.size.width, height: r.size.height)
            } else if let tx = pr.targetX, let ty = pr.targetY {
                let ly = primaryH - ty
                targetAppKitRect = CGRect(x: tx - 16, y: ly - 16, width: 32, height: 32)
            }
            if let tr = targetAppKitRect {
                let anchorGap: CGFloat = 16.0
                originX = tr.midX - guideWidth / 2.0
                let belowY = tr.minY - height - anchorGap
                let aboveY = tr.maxY + anchorGap
                if belowY >= visible.minY + 8 {
                    originY = belowY
                } else if aboveY + height <= visible.maxY - 8 {
                    originY = aboveY
                } else {
                    originY = max(visible.minY + 8, min(belowY, visible.maxY - height - 8))
                }
                originX = max(visible.minX + 8, min(originX, visible.maxX - guideWidth - 8))
            }
        }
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
        orderOverlayFront()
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
        orderOverlayFront()
        ensureTimer()
        overlayView.needsDisplay = true
    }

    private func handleAnnotate(_ obj: [String: Any]) {
        let shouldClear = (obj["clear"] as? Bool) ?? false
        if shouldClear {
            overlayView.annotations.removeAll()
            overlayView.hoveredAnnotationID = nil
        }
        let now = ProcessInfo.processInfo.systemUptime
        if let rawItems = obj["items"] as? [[String: Any]] {
            for item in rawItems {
                let id = (item["id"] as? String) ?? UUID().uuidString
                let kind = ((item["kind"] as? String) ?? "ring").lowercased()
                let x = CGFloat(doubleVal(item["x"]) ?? 0.0)
                let y = CGFloat(doubleVal(item["y"]) ?? 0.0)
                let x2 = CGFloat(doubleVal(item["x2"]) ?? Double(x))
                let y2 = CGFloat(doubleVal(item["y2"]) ?? Double(y))
                let rect = rectFromArray(item["rect"])
                let label = (item["label"] as? String) ?? ""
                let stepNum = intVal(item["step_num"])
                let color = parseColor(item["color"], fallback: cyanBright)
                let expiresAt = doubleVal(item["ttl_sec"]).map { now + max(0.2, $0) }
                let ann = AnnotationItem(
                    id: id,
                    kind: kind,
                    x: x,
                    y: y,
                    x2: x2,
                    y2: y2,
                    rect: rect,
                    label: label,
                    stepNum: stepNum,
                    color: color,
                    expiresAt: expiresAt
                )
                overlayView.annotations.removeAll { $0.id == id }
                overlayView.annotations.append(ann)
            }
        }
        ensureOverlayFrame()
        if !overlayView.annotations.isEmpty {
            orderOverlayFront()
            ensureTimer()
        } else if !active && overlayView.numberBadges.isEmpty && overlayView.highlight == nil {
            overlayPanel.orderOut(nil)
        }
        syncTakeoverMonitor()
        overlayView.needsDisplay = true
    }

    private func handleClearAnnotations() {
        overlayView.annotations.removeAll()
        overlayView.hoveredAnnotationID = nil
        syncTakeoverMonitor()
        overlayView.needsDisplay = true
        if !active && overlayView.numberBadges.isEmpty && overlayView.highlight == nil && overlayView.previewTargetPoint == nil && overlayView.previewTargetRect == nil {
            overlayPanel.orderOut(nil)
        }
    }

    private func tick() {
        let now = ProcessInfo.processInfo.systemUptime
        if !active {
            overlayView.advance(now: now)
            overlayView.needsDisplay = true
            let hasPreview = (overlayView.previewTargetPoint != nil || overlayView.previewTargetRect != nil)
            let hasExpiringAnn = overlayView.annotations.contains { $0.expiresAt != nil }
            if overlayView.highlight == nil && !hasExpiringAnn && !hasPreview {
                stopTimer()
                if overlayView.numberBadges.isEmpty && overlayView.annotations.isEmpty {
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
        isDucked = false
        isDraggingHUD = false
        guidePanel.cancelDrag()
        doneHideAt = 0
        pendingRequest = nil
        micActive = false
        guidePanel.makeFirstResponder(nil)
        guidePanel.resignKey()
        guidePanel.allowKey = false
        takeoverMode = "full"
        targetWindowRect = .zero
        pendingSequence.removeAll()
        takeoverEnabled = false
        overlayView.active = false
        overlayView.clearEffects()
        overlayView.highlight = nil
        overlayView.previewTargetPoint = nil
        overlayView.previewTargetRect = nil
        overlayView.previewTargetLabel = ""
        syncTakeoverMonitor()
        if overlayView.numberBadges.isEmpty && overlayView.annotations.isEmpty {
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
