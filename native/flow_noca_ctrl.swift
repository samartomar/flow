// Native macOS ScreenCaptureKit + CGEvent + AX + Vision controller daemon for Flow's NOCA mode.
//
// Zero external dependencies; uses only Apple system frameworks.
// Communicates over NDJSON stdin/stdout: one JSON command per line -> one JSON response per line
// with matching `id`. Exits cleanly on EOF or {"cmd":"quit"} after releasing modifiers/buttons.

import AppKit
import ApplicationServices
import Carbon.HIToolbox
import CoreGraphics
import Foundation
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers
import Vision

// MARK: - Constants & Shared State

private let DEFAULT_FLOW_EVENT_MARKER: Int64 = 0x464C4F57 // "FLOW"
private let FLOW_EVENT_MARKER: Int64 = {
    if let raw = ProcessInfo.processInfo.environment["FLOW_NOCA_EVENT_MARKER"]?
        .trimmingCharacters(in: .whitespacesAndNewlines),
       !raw.isEmpty,
       let parsed = Int64(raw),
       parsed != 0 {
        return parsed
    }
    return DEFAULT_FLOW_EVENT_MARKER
}()
private let isAborting = LockedBox<Bool>(false)
private let axProbeQueue = DispatchQueue(
    label: "dev.samartomar.flow.noca-ctrl.ax-probe",
    qos: .userInteractive,
    attributes: .concurrent
)
private let axProbeConcurrencySem = DispatchSemaphore(value: 2)
private let axSnapshotQueue = DispatchQueue(
    label: "dev.samartomar.flow.noca-ctrl.ax-snapshot",
    qos: .userInteractive,
    attributes: .concurrent
)
private let axSnapshotConcurrencySem = DispatchSemaphore(value: 2)
private let defaultMaxEdge = 1280
private let defaultJpegQuality = 0.78
private let maxAxNodesCap = 150
private let axPasswordTimeoutMs = 120
private let axSnapshotTimeoutMs = 250
private let ocrTimeoutMs = 300
private let glideTotalSteps = 14
private let glideStepDelaySec: TimeInterval = 0.010
private let driftThresholdPt: CGFloat = 12.0
private let handDeltaMaxPt: CGFloat = 200.0

private let modifierKeyCodes: [(name: String, code: CGKeyCode, flag: CGEventFlags)] = [
    ("command", 55, .maskCommand),
    ("rcommand", 54, .maskCommand),
    ("shift", 56, .maskShift),
    ("rshift", 60, .maskShift),
    ("option", 58, .maskAlternate),
    ("roption", 61, .maskAlternate),
    ("control", 59, .maskControl),
    ("rcontrol", 62, .maskControl),
]

private final class LockedBox<T>: @unchecked Sendable {
    private let lock = NSLock()
    private var storage: T

    init(_ initial: T) {
        self.storage = initial
    }

    func get() -> T {
        lock.lock()
        defer { lock.unlock() }
        return storage
    }

    func set(_ value: T) {
        lock.lock()
        storage = value
        lock.unlock()
    }

    func modify(_ fn: (inout T) -> Void) {
        lock.lock()
        fn(&storage)
        lock.unlock()
    }
}

private final class NativeFrameGate {
    static let cols = 256
    static let rows = 160
    static let threshold = 8
    static let maxRects = 32
    private var baseline: [UInt8]?

    func reset(with image: CGImage) {
        baseline = sampleGrid(image)
    }

    func sampleGrid(_ image: CGImage) -> [UInt8]? {
        let w = Self.cols
        let h = Self.rows
        var buf = [UInt8](repeating: 0, count: w * h)
        let colorSpace = CGColorSpaceCreateDeviceGray()
        let ok = buf.withUnsafeMutableBytes { ptr -> Bool in
            guard let base = ptr.baseAddress,
                  let ctx = CGContext(
                      data: base,
                      width: w,
                      height: h,
                      bitsPerComponent: 8,
                      bytesPerRow: w,
                      space: colorSpace,
                      bitmapInfo: CGImageAlphaInfo.none.rawValue
                  ) else {
                return false
            }
            ctx.interpolationQuality = .low
            ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
            return true
        }
        return ok ? buf : nil
    }

    func compare(with image: CGImage) -> [String: Any] {
        guard let cur = sampleGrid(image) else {
            return ["changed_rects": [], "changed_area_ratio": 0.0, "caret_only": false, "has_baseline": false]
        }
        guard let base = baseline, base.count == cur.count else {
            baseline = cur
            return ["changed_rects": [], "changed_area_ratio": 0.0, "caret_only": false, "has_baseline": false]
        }
        let topSkipRows = Int(Double(Self.rows) * 0.03)
        var rawChangedNonBar = 0
        var runs: [(c0: Int, c1: Int, r0: Int, r1: Int)] = []
        var openRuns: [Int: Int] = [:]
        for r in 0..<Self.rows {
            if r < topSkipRows {
                openRuns.removeAll()
                continue
            }
            var nextOpen: [Int: Int] = [:]
            var runStart: Int?
            for c in 0...Self.cols {
                let changed: Bool
                if c < Self.cols {
                    let idx = r * Self.cols + c
                    let diff = abs(Int(cur[idx]) - Int(base[idx]))
                    changed = diff > Self.threshold
                } else {
                    changed = false
                }
                if changed {
                    rawChangedNonBar += 1
                    if runStart == nil { runStart = c }
                    continue
                }
                guard let c0 = runStart else { continue }
                runStart = nil
                let c1 = c - 1
                if let existingIdx = openRuns[c0], runs[existingIdx].c1 == c1 {
                    runs[existingIdx].r1 = r
                    nextOpen[c0] = existingIdx
                } else if runs.count < 256 {
                    nextOpen[c0] = runs.count
                    runs.append((c0, c1, r, r))
                }
            }
            openRuns = nextOpen
        }

        // Convert runs to normalized 0..1000 rects, separating caret-like narrow slivers.
        var significantRects: [[Double]] = []
        var significantCells = 0
        var sawOnlyCaret = rawChangedNonBar > 0
        for run in runs {
            let cellW = run.c1 - run.c0 + 1
            let cellH = run.r1 - run.r0 + 1
            let x = (Double(run.c0) / Double(Self.cols)) * 1000.0
            let y = (Double(run.r0) / Double(Self.rows)) * 1000.0
            let w = (Double(cellW) / Double(Self.cols)) * 1000.0
            let h = (Double(cellH) / Double(Self.rows)) * 1000.0
            let isCaretSliver = (w <= 8.0 && h <= 45.0) || (cellW == 1 && cellH <= 6)
            if isCaretSliver {
                continue
            }
            sawOnlyCaret = false
            significantCells += cellW * cellH
            if significantRects.count < Self.maxRects {
                significantRects.append([
                    (x * 10.0).rounded() / 10.0,
                    (y * 10.0).rounded() / 10.0,
                    (w * 10.0).rounded() / 10.0,
                    (h * 10.0).rounded() / 10.0,
                ])
            }
        }
        let bodyCells = max(1, (Self.rows - topSkipRows) * Self.cols)
        let ratio = Double(significantCells) / Double(bodyCells)
        let caretOnly = rawChangedNonBar > 0 && sawOnlyCaret
        return [
            "changed_rects": significantRects,
            "changed_area_ratio": (ratio * 1_000_000.0).rounded() / 1_000_000.0,
            "caret_only": caretOnly,
            "has_baseline": true,
        ]
    }
}

private final class ControllerState {
    private let lock = NSLock()
    private var axRefs: [String: AXUIElement] = [:]
    private var stateCounter: Int = 0
    private let frameGate = NativeFrameGate()

    func nextStateId() -> String {
        lock.lock()
        defer { lock.unlock() }
        stateCounter += 1
        return "native-\(stateCounter)"
    }

    func replaceAxRefs(_ refs: [String: AXUIElement]) {
        lock.lock()
        axRefs = refs
        lock.unlock()
    }

    func axElement(for ref: String) -> AXUIElement? {
        lock.lock()
        defer { lock.unlock() }
        return axRefs[ref]
    }

    func resetFrameGate(with image: CGImage) {
        lock.lock()
        frameGate.reset(with: image)
        lock.unlock()
    }

    func compareFrameGate(with image: CGImage) -> [String: Any] {
        lock.lock()
        defer { lock.unlock() }
        return frameGate.compare(with: image)
    }
}

// MARK: - JSON Helpers

private let outputLock = NSLock()

private func emitJSON(_ object: [String: Any]) {
    outputLock.lock()
    defer { outputLock.unlock() }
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
    if let s = value as? String { return Int(s.trimmingCharacters(in: .whitespaces)) }
    return nil
}

private func boolVal(_ value: Any?) -> Bool? {
    if let b = value as? Bool { return b }
    if let n = value as? NSNumber { return n.boolValue }
    return nil
}

private func stringVal(_ value: Any?) -> String? {
    if let s = value as? String { return s }
    return nil
}

private func errorResponse(id: Any?, code: String, message: String) -> [String: Any] {
    var obj: [String: Any] = [
        "ok": false,
        "code": code,
        "error": message,
    ]
    if let id = id { obj["id"] = id }
    return obj
}

// MARK: - Event Posting & Safety Helpers

private func markAndPost(_ event: CGEvent, tap: CGEventTapLocation = .cghidEventTap) {
    event.setIntegerValueField(.eventSourceUserData, value: FLOW_EVENT_MARKER)
    event.post(tap: tap)
}

private func currentCursorLocation() -> CGPoint {
    return CGEvent(source: nil)?.location ?? .zero
}

private func anyMouseButtonPressed() -> Bool {
    return CGEventSource.buttonState(.combinedSessionState, button: .left)
        || CGEventSource.buttonState(.combinedSessionState, button: .right)
}

private func releaseModifiers() {
    for entry in modifierKeyCodes {
        if let ev = CGEvent(keyboardEventSource: nil, virtualKey: entry.code, keyDown: false) {
            ev.flags = []
            markAndPost(ev)
        }
    }
    let pt = currentCursorLocation()
    if let leftUp = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left) {
        markAndPost(leftUp)
    }
    if let rightUp = CGEvent(mouseEventSource: nil, mouseType: .rightMouseUp, mouseCursorPosition: pt, mouseButton: .right) {
        markAndPost(rightUp)
    }
}

private func easeOutCubic(_ t: Double) -> Double {
    let c = max(0.0, min(1.0, t))
    let inv = 1.0 - c
    return 1.0 - inv * inv * inv
}

private func clamp(_ value: CGFloat, low: CGFloat, high: CGFloat) -> CGFloat {
    return max(low, min(high, value))
}

private func postMouseMove(to point: CGPoint, dragging: Bool = false) {
    let type: CGEventType = dragging ? .leftMouseDragged : .mouseMoved
    if let ev = CGEvent(mouseEventSource: nil, mouseType: type, mouseCursorPosition: point, mouseButton: .left) {
        markAndPost(ev)
    }
}

/// Eased cursor glide checking for physical pointer drift between steps.
/// Returns false when user drift exceeds 12 pt (confirmed after a 10ms recheck).
private func glideCursor(to target: CGPoint, enabled: Bool, dragging: Bool = false) -> Bool {
    if !enabled {
        postMouseMove(to: target, dragging: dragging)
        return true
    }
    let start = currentCursorLocation()
    let totalDist = hypot(target.x - start.x, target.y - start.y)
    if totalDist < 3.0 {
        postMouseMove(to: target, dragging: dragging)
        return true
    }
    var expected = start
    for step in 1...glideTotalSteps {
        if isAborting.get() {
            return false
        }
        if step > 1 {
            let actual = currentCursorLocation()
            if hypot(actual.x - expected.x, actual.y - expected.y) > driftThresholdPt {
                Thread.sleep(forTimeInterval: 0.010)
                let recheck = currentCursorLocation()
                if hypot(recheck.x - expected.x, recheck.y - expected.y) > driftThresholdPt {
                    return false
                }
            }
        }
        let frac = easeOutCubic(Double(step) / Double(glideTotalSteps))
        let next = CGPoint(
            x: start.x + (target.x - start.x) * CGFloat(frac),
            y: start.y + (target.y - start.y) * CGFloat(frac)
        )
        postMouseMove(to: next, dragging: dragging)
        expected = next
        if step < glideTotalSteps {
            Thread.sleep(forTimeInterval: glideStepDelaySec)
        }
    }
    return true
}

// MARK: - Window Metadata Helpers

private func listOnScreenWindows() -> (roots: [[String: Any]], frontWindow: [String: Any]?) {
    let opts: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
    guard let list = CGWindowListCopyWindowInfo(opts, kCGNullWindowID) as? [[String: Any]] else {
        return ([], nil)
    }
    let myPid = Int(ProcessInfo.processInfo.processIdentifier)
    var roots: [[String: Any]] = []
    var frontWindow: [String: Any]?
    var seenFront = false

    for info in list {
        let layer = intVal(info[kCGWindowLayer as String]) ?? 0
        if layer != 0 { continue }
        let pid = intVal(info[kCGWindowOwnerPID as String]) ?? 0
        if pid <= 0 || pid == myPid { continue }
        guard let boundsDict = info[kCGWindowBounds as String] as? [String: Any],
              let bx = doubleVal(boundsDict["X"]),
              let by = doubleVal(boundsDict["Y"]),
              let bw = doubleVal(boundsDict["Width"]),
              let bh = doubleVal(boundsDict["Height"]),
              bw >= 40, bh >= 40 else {
            continue
        }
        let winId = intVal(info[kCGWindowNumber as String]) ?? 0
        let ownerName = stringVal(info[kCGWindowOwnerName as String]) ?? ""
        let title = stringVal(info[kCGWindowName as String]) ?? ""
        let app = NSRunningApplication(processIdentifier: pid_t(pid))
        let bundleId = app?.bundleIdentifier ?? ""
        let appName = app?.localizedName ?? ownerName
        let isFront = !seenFront
        if isFront { seenFront = true }
        let entry: [String: Any] = [
            "root_id": "win-\(winId)",
            "window_id": winId,
            "pid": pid,
            "bundle_id": bundleId,
            "app_name": appName,
            "title": title,
            "focused": isFront,
            "active": isFront,
            "bounds": ["x": bx, "y": by, "width": bw, "height": bh],
        ]
        if isFront {
            frontWindow = entry
        }
        roots.append(entry)
    }
    return (roots, frontWindow)
}

private func frontmostAppPid() -> pid_t {
    let sysWide = AXUIElementCreateSystemWide()
    AXUIElementSetMessagingTimeout(sysWide, 0.1)
    if let focusedAppVal = axCopyAttribute(sysWide, kAXFocusedApplicationAttribute).value,
       CFGetTypeID(focusedAppVal) == AXUIElementGetTypeID() {
        let appEl = focusedAppVal as! AXUIElement
        var pid: pid_t = 0
        if AXUIElementGetPid(appEl, &pid) == .success, pid > 0 {
            return pid
        }
    }
    if let front = listOnScreenWindows().frontWindow, let pid = intVal(front["pid"]), pid > 0 {
        return pid_t(pid)
    }
    return 0
}

// MARK: - Accessibility Helpers

private func axCopyAttribute(_ element: AXUIElement, _ attribute: String) -> (err: AXError, value: CFTypeRef?) {
    var val: CFTypeRef?
    let err = AXUIElementCopyAttributeValue(element, attribute as CFString, &val)
    return (err, val)
}

private func axString(_ value: CFTypeRef?) -> String {
    if let s = value as? String { return s }
    return ""
}

private func axBool(_ value: CFTypeRef?) -> Bool {
    if let b = value as? Bool { return b }
    if let n = value as? NSNumber { return n.boolValue }
    return false
}

private func axBounds(position: CFTypeRef?, size: CFTypeRef?) -> CGRect? {
    guard let posRef = position, let sizeRef = size,
          CFGetTypeID(posRef) == AXValueGetTypeID(),
          CFGetTypeID(sizeRef) == AXValueGetTypeID() else {
        return nil
    }
    let posVal = posRef as! AXValue
    let sizeVal = sizeRef as! AXValue
    var pt = CGPoint.zero
    var sz = CGSize.zero
    guard AXValueGetValue(posVal, .cgPoint, &pt),
          AXValueGetValue(sizeVal, .cgSize, &sz),
          sz.width > 0, sz.height > 0 else {
        return nil
    }
    return CGRect(origin: pt, size: sz)
}

private enum SecureCheckResult {
    case secure
    case notSecure
    case error(AXError)
}

private func checkSecureElement(_ element: AXUIElement) -> SecureCheckResult {
    AXUIElementSetMessagingTimeout(element, 0.1)
    let roleRes = axCopyAttribute(element, kAXRoleAttribute)
    if roleRes.err == .success {
        if axString(roleRes.value) == "AXSecureTextField" {
            return .secure
        }
    } else if roleRes.err != .noValue && roleRes.err != .attributeUnsupported {
        return .error(roleRes.err)
    }
    let subRes = axCopyAttribute(element, kAXSubroleAttribute)
    if subRes.err == .success {
        if axString(subRes.value).lowercased().contains("securetextfield") {
            return .secure
        }
        return .notSecure
    } else if subRes.err == .noValue || subRes.err == .attributeUnsupported {
        return .notSecure
    }
    return .error(subRes.err)
}

private func isSecureElement(_ element: AXUIElement) -> Bool {
    switch checkSecureElement(element) {
    case .secure, .error:
        return true
    case .notSecure:
        return false
    }
}

private func focusedElement(on target: AXUIElement) -> (err: AXError, element: AXUIElement?) {
    var val: CFTypeRef?
    let err = AXUIElementCopyAttributeValue(target, kAXFocusedUIElementAttribute as CFString, &val)
    if err != .success || val == nil {
        return (err, nil)
    }
    guard CFGetTypeID(val!) == AXUIElementGetTypeID() else {
        return (.failure, nil)
    }
    return (.success, (val! as! AXUIElement))
}

private func isFocusedFieldSecure() -> Bool {
    if IsSecureEventInputEnabled() {
        return true
    }
    guard AXIsProcessTrusted() else {
        return true
    }
    let sysWide = AXUIElementCreateSystemWide()
    AXUIElementSetMessagingTimeout(sysWide, 0.1)
    let sysRes = focusedElement(on: sysWide)
    if let sysEl = sysRes.element {
        if isSecureElement(sysEl) {
            return true
        }
    } else if sysRes.err != .noValue && sysRes.err != .attributeUnsupported && sysRes.err != .success {
        return true
    }
    let pid = frontmostAppPid()
    if pid > 0 {
        let appEl = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(appEl, 0.1)
        let appRes = focusedElement(on: appEl)
        if let appFocus = appRes.element {
            if isSecureElement(appFocus) {
                return true
            }
        } else if appRes.err != .noValue && appRes.err != .attributeUnsupported && appRes.err != .success {
            return true
        }
    }
    return false
}

/// Fail-closed probe for focused AXSecureTextField bounds (bounded 120ms timeout).
private func probePasswordFieldRects() -> (ok: Bool, rects: [CGRect], error: String?) {
    guard AXIsProcessTrusted() else {
        return (false, [], "Accessibility permission is required to check password fields")
    }
    if axProbeConcurrencySem.wait(timeout: .now() + .milliseconds(20)) == .timedOut {
        return (false, [], "password_probe_failed: AX probe queue busy")
    }
    let resultBox = LockedBox<(ok: Bool, rects: [CGRect], error: String?)>((false, [], "Password probe did not complete"))
    let sem = DispatchSemaphore(value: 0)
    axProbeQueue.async {
        defer { axProbeConcurrencySem.signal() }
        var rects: [CGRect] = []
        var probeError: String?

        func inspect(_ el: AXUIElement) {
            switch checkSecureElement(el) {
            case .error(let err):
                probeError = "password_probe_failed: AX role probe failed (error \(err.rawValue))"
            case .secure:
                AXUIElementSetMessagingTimeout(el, 0.1)
                let pos = axCopyAttribute(el, kAXPositionAttribute).value
                let size = axCopyAttribute(el, kAXSizeAttribute).value
                if let rect = axBounds(position: pos, size: size) {
                    if !rects.contains(where: { $0.equalTo(rect) }) {
                        rects.append(rect)
                    }
                } else {
                    probeError = "password_probe_failed: Could not read bounds of focused secure field"
                }
            case .notSecure:
                break
            }
        }

        let sysWide = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(sysWide, 0.1)
        let sysRes = focusedElement(on: sysWide)
        if let el = sysRes.element {
            inspect(el)
        } else if sysRes.err != .noValue && sysRes.err != .attributeUnsupported && sysRes.err != .success {
            probeError = "password_probe_failed: System-wide AX focus probe failed (error \(sysRes.err.rawValue))"
        }

        let pid = frontmostAppPid()
        if probeError == nil && pid > 0 {
            let appEl = AXUIElementCreateApplication(pid)
            AXUIElementSetMessagingTimeout(appEl, 0.1)
            let appRes = focusedElement(on: appEl)
            if let el = appRes.element {
                inspect(el)
            } else if appRes.err != .noValue && appRes.err != .attributeUnsupported && appRes.err != .success {
                probeError = "password_probe_failed: Frontmost app AX focus probe failed (error \(appRes.err.rawValue))"
            }
        }

        if probeError == nil && IsSecureEventInputEnabled() && rects.isEmpty {
            probeError = "password_probe_failed: secure event input active"
        }

        if let err = probeError {
            resultBox.set((false, [], err))
        } else {
            resultBox.set((true, rects, nil))
        }
        sem.signal()
    }

    let waited = sem.wait(timeout: .now() + .milliseconds(axPasswordTimeoutMs))
    if waited == .timedOut {
        return (false, [], "password_probe_failed: Password field AX probe timed out after \(axPasswordTimeoutMs)ms")
    }
    return resultBox.get()
}

// MARK: - Image Encoding & Masking Helpers

private func encodeCGImage(_ image: CGImage, format: String, quality: Double) -> (data: Data, mediaType: String)? {
    let wantPng = format.lowercased() == "png"
    let uti = (wantPng ? UTType.png.identifier : UTType.jpeg.identifier) as CFString
    let mediaType = wantPng ? "image/png" : "image/jpeg"
    let buffer = NSMutableData()
    guard let dest = CGImageDestinationCreateWithData(buffer, uti, 1, nil) else {
        return nil
    }
    let props: [CFString: Any]
    if wantPng {
        props = [:]
    } else {
        let clampedQ = max(0.2, min(0.98, quality))
        props = [kCGImageDestinationLossyCompressionQuality: clampedQ]
    }
    CGImageDestinationAddImage(dest, image, props as CFDictionary)
    guard CGImageDestinationFinalize(dest) else {
        return nil
    }
    return (buffer as Data, mediaType)
}

private func applyBlackMasks(
    to image: CGImage,
    desktopRects: [CGRect],
    imagePxRects: [CGRect],
    captureBounds: CGRect
) -> (image: CGImage, maskedCount: Int)? {
    let imgW = image.width
    let imgH = image.height
    guard !desktopRects.isEmpty || !imagePxRects.isEmpty else {
        return (image, 0)
    }
    guard imgW > 0, imgH > 0,
          let colorSpace = CGColorSpace(name: CGColorSpace.sRGB),
          let ctx = CGContext(
              data: nil,
              width: imgW,
              height: imgH,
              bitsPerComponent: 8,
              bytesPerRow: 0,
              space: colorSpace,
              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
          ) else {
        return nil
    }
    ctx.draw(image, in: CGRect(x: 0, y: 0, width: imgW, height: imgH))
    ctx.setFillColor(CGColor(red: 0, green: 0, blue: 0, alpha: 1))

    var masked = 0
    let scaleX = captureBounds.width > 0 ? CGFloat(imgW) / captureBounds.width : 1.0
    let scaleY = captureBounds.height > 0 ? CGFloat(imgH) / captureBounds.height : 1.0

    func paintTopLeftRect(_ r: CGRect) {
        let x1 = max(0, min(CGFloat(imgW), r.minX))
        let y1 = max(0, min(CGFloat(imgH), r.minY))
        let x2 = max(0, min(CGFloat(imgW), r.maxX))
        let y2 = max(0, min(CGFloat(imgH), r.maxY))
        guard x2 > x1, y2 > y1 else { return }
        let cgY = CGFloat(imgH) - y2
        ctx.fill(CGRect(x: x1, y: cgY, width: x2 - x1, height: y2 - y1))
        masked += 1
    }

    for r in desktopRects {
        let mapped = CGRect(
            x: (r.origin.x - captureBounds.origin.x) * scaleX,
            y: (r.origin.y - captureBounds.origin.y) * scaleY,
            width: r.size.width * scaleX,
            height: r.size.height * scaleY
        )
        paintTopLeftRect(mapped)
    }
    for r in imagePxRects {
        paintTopLeftRect(r)
    }

    guard let out = ctx.makeImage() else {
        return nil
    }
    return (out, masked)
}

private func parseRectArrays(_ raw: Any?) -> [CGRect] {
    guard let list = raw as? [[Any]] else { return [] }
    var out: [CGRect] = []
    for item in list {
        guard item.count == 4,
              let x = doubleVal(item[0]),
              let y = doubleVal(item[1]),
              let w = doubleVal(item[2]),
              let h = doubleVal(item[3]),
              w > 0, h > 0 else {
            continue
        }
        out.append(CGRect(x: x, y: y, width: w, height: h))
    }
    return out
}

// MARK: - Command Handlers

private let defaultLumaW = 64
private let defaultLumaH = 36

private func computeLumaGrid(_ image: CGImage, width: Int = defaultLumaW, height: Int = defaultLumaH) -> Data? {
    let w = max(1, width)
    let h = max(1, height)
    var buf = [UInt8](repeating: 0, count: w * h)
    let colorSpace = CGColorSpaceCreateDeviceGray()
    let ok = buf.withUnsafeMutableBytes { ptr -> Bool in
        guard let base = ptr.baseAddress,
              let ctx = CGContext(
                  data: base,
                  width: w,
                  height: h,
                  bitsPerComponent: 8,
                  bytesPerRow: w,
                  space: colorSpace,
                  bitmapInfo: CGImageAlphaInfo.none.rawValue
              ) else {
            return false
        }
        ctx.interpolationQuality = .low
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
        return true
    }
    return ok ? Data(buf) : nil
}

@available(macOS 14.0, *)
private func displayBackingScale(
    for bounds: CGRect,
    displays: [SCDisplay],
    preferredDisplayId: CGDirectDisplayID? = nil
) -> CGFloat {
    let targetDisplayId: CGDirectDisplayID = {
        if let pid = preferredDisplayId { return pid }
        let center = CGPoint(x: bounds.midX, y: bounds.midY)
        if let match = displays.first(where: { $0.frame.contains(center) }) {
            return match.displayID
        }
        if let match = displays.first(where: { $0.frame.intersects(bounds) }) {
            return match.displayID
        }
        return CGMainDisplayID()
    }()
    if let mode = CGDisplayCopyDisplayMode(targetDisplayId), mode.width > 0 {
        return max(1.0, CGFloat(mode.pixelWidth) / CGFloat(mode.width))
    }
    return 2.0
}

private func handleCapture(_ cmd: [String: Any], state: ControllerState) -> [String: Any] {
    let reqId = cmd["id"]
    guard #available(macOS 14.0, *) else {
        return errorResponse(id: reqId, code: "unsupported_macos", message: "ScreenCaptureKit capture requires macOS 14.0 or later")
    }
    guard CGPreflightScreenCaptureAccess() else {
        return errorResponse(id: reqId, code: "screen_permission_denied", message: "Screen Recording permission is required")
    }

    let maxEdge = max(320, min(4096, intVal(cmd["max_edge"]) ?? defaultMaxEdge))
    let format = stringVal(cmd["format"]) ?? "jpeg"
    let quality = doubleVal(cmd["quality"]) ?? defaultJpegQuality
    let lumaOnly = boolVal(cmd["luma_only"]) ?? false
    let maskPasswordFields = boolVal(cmd["mask_password_fields"]) ?? false
    let maskSpace = (stringVal(cmd["mask_rects_space"]) ?? "desktop_px").lowercased()
    let rawMaskRects = parseRectArrays(cmd["mask_rects"])
    let excludePids = Set(((cmd["exclude_pids"] as? [Any]) ?? []).compactMap { intVal($0).map { pid_t($0) } })

    var targetWindowId: Int?
    if let wid = intVal(cmd["window_id"]), wid > 0 {
        targetWindowId = wid
    } else if let rid = stringVal(cmd["root_id"]), !rid.isEmpty {
        let stripped = rid.hasPrefix("win-") ? String(rid.dropFirst(4)) : rid
        if let wid = intVal(stripped), wid > 0 {
            targetWindowId = wid
        }
    }

    var desktopMasks: [CGRect] = maskSpace == "image_px" ? [] : rawMaskRects
    let imageMasks: [CGRect] = maskSpace == "image_px" ? rawMaskRects : []

    if maskPasswordFields {
        let probe = probePasswordFieldRects()
        if !probe.ok {
            return errorResponse(
                id: reqId,
                code: "password_probe_failed",
                message: probe.error ?? "Password field probe failed"
            )
        }
        desktopMasks.append(contentsOf: probe.rects)
    }

    // Fetch shareable content on a bounded semaphore.
    let contentBox = LockedBox<(content: SCShareableContent?, error: Error?)>((nil, nil))
    let contentSem = DispatchSemaphore(value: 0)
    SCShareableContent.getExcludingDesktopWindows(false, onScreenWindowsOnly: true) { content, error in
        contentBox.set((content, error))
        contentSem.signal()
    }
    if contentSem.wait(timeout: .now() + .seconds(4)) == .timedOut {
        return errorResponse(id: reqId, code: "capture_timeout", message: "SCShareableContent timed out")
    }
    let contentResult = contentBox.get()
    guard let shareable = contentResult.content else {
        let msg = contentResult.error?.localizedDescription ?? "Failed to enumerate displays"
        return errorResponse(id: reqId, code: "capture_failed", message: msg)
    }

    let filter: SCContentFilter
    let captureBounds: CGRect
    var matchedDisplayId: CGDirectDisplayID?
    if let wid = targetWindowId,
       let targetWin = shareable.windows.first(where: { Int($0.windowID) == wid }) {
        filter = SCContentFilter(desktopIndependentWindow: targetWin)
        captureBounds = targetWin.frame
    } else {
        let mainId = CGMainDisplayID()
        guard let display = shareable.displays.first(where: { $0.displayID == mainId }) ?? shareable.displays.first else {
            return errorResponse(id: reqId, code: "no_display", message: "No active display found")
        }
        let excludedApps = shareable.applications.filter { excludePids.contains($0.processID) }
        filter = SCContentFilter(display: display, excludingApplications: excludedApps, exceptingWindows: [])
        captureBounds = display.frame
        matchedDisplayId = display.displayID
    }

    let backingScale: CGFloat = displayBackingScale(
        for: captureBounds,
        displays: shareable.displays,
        preferredDisplayId: matchedDisplayId
    )
    let rawW = max(1.0, captureBounds.width * backingScale)
    let rawH = max(1.0, captureBounds.height * backingScale)
    let longest = max(rawW, rawH)
    let scaleFactor = longest > CGFloat(maxEdge) ? CGFloat(maxEdge) / longest : 1.0
    let targetW = max(1, Int(round(rawW * scaleFactor)))
    let targetH = max(1, Int(round(rawH * scaleFactor)))

    let config = SCStreamConfiguration()
    config.width = targetW
    config.height = targetH
    config.showsCursor = false
    config.scalesToFit = true
    config.pixelFormat = kCVPixelFormatType_32BGRA

    let imgBox = LockedBox<(image: CGImage?, error: Error?)>((nil, nil))
    let imgSem = DispatchSemaphore(value: 0)
    SCScreenshotManager.captureImage(contentFilter: filter, configuration: config) { image, error in
        imgBox.set((image, error))
        imgSem.signal()
    }
    if imgSem.wait(timeout: .now() + .seconds(4)) == .timedOut {
        return errorResponse(id: reqId, code: "capture_timeout", message: "SCScreenshotManager timed out")
    }
    let imgResult = imgBox.get()
    guard let capturedImage = imgResult.image else {
        let msg = imgResult.error?.localizedDescription ?? "ScreenCaptureKit returned no image"
        return errorResponse(id: reqId, code: "capture_failed", message: msg)
    }

    guard let masked = applyBlackMasks(
        to: capturedImage,
        desktopRects: desktopMasks,
        imagePxRects: imageMasks,
        captureBounds: captureBounds
    ) else {
        return errorResponse(id: reqId, code: "mask_failed", message: "Failed to apply password field mask")
    }
    let lumaData = computeLumaGrid(masked.image, width: defaultLumaW, height: defaultLumaH)
    let resetGate = (boolVal(cmd["reset_frame_gate"]) ?? false) || !lumaOnly
    let frameGateInfo: [String: Any]
    if resetGate {
        state.resetFrameGate(with: masked.image)
        frameGateInfo = ["changed_rects": [], "changed_area_ratio": 0.0, "caret_only": false, "has_baseline": true]
    } else {
        frameGateInfo = state.compareFrameGate(with: masked.image)
    }
    var imgB64 = ""
    var mediaType = "image/\(format == "png" ? "png" : "jpeg")"
    if !lumaOnly {
        guard let encoded = encodeCGImage(masked.image, format: format, quality: quality) else {
            return errorResponse(id: reqId, code: "encode_failed", message: "Failed to encode screenshot")
        }
        imgB64 = encoded.data.base64EncodedString()
        mediaType = encoded.mediaType
    }

    let cursor = currentCursorLocation()
    let frontWin = listOnScreenWindows().frontWindow ?? [:]
    let imgW = masked.image.width
    let imgH = masked.image.height
    let effectiveScale = captureBounds.width > 0 ? Double(imgW) / Double(captureBounds.width) : Double(backingScale)

    var resp: [String: Any] = [
        "ok": true,
        "state_id": state.nextStateId(),
        "base64": imgB64,
        "media_type": mediaType,
        "luma_b64": lumaData?.base64EncodedString() ?? "",
        "luma_w": defaultLumaW,
        "luma_h": defaultLumaH,
        "frame_gate": frameGateInfo,
        "geometry": [
            "capture_bounds_desktop_px": [
                "x": captureBounds.origin.x,
                "y": captureBounds.origin.y,
                "width": captureBounds.size.width,
                "height": captureBounds.size.height,
            ],
            "capture_origin_desktop_px": [
                "x": captureBounds.origin.x,
                "y": captureBounds.origin.y,
            ],
            "image_width_px": imgW,
            "image_height_px": imgH,
            "display_scale": effectiveScale,
        ],
        "cursor": [
            "x": Double(cursor.x),
            "y": Double(cursor.y),
        ],
        "front_window": frontWin,
        "masked_count": masked.maskedCount,
    ]
    if let reqId = reqId { resp["id"] = reqId }
    return resp
}

// MARK: - Key Code Mapping

private func keyCodeForName(_ raw: String) -> (code: CGKeyCode, shift: Bool)? {
    let key = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    switch key {
    case "return", "enter": return (36, false)
    case "tab": return (48, false)
    case "space": return (49, false)
    case "delete", "backspace": return (51, false)
    case "escape", "esc": return (53, false)
    case "forwarddelete": return (117, false)
    case "left", "leftarrow": return (123, false)
    case "right", "rightarrow": return (124, false)
    case "down", "downarrow": return (125, false)
    case "up", "uparrow": return (126, false)
    case "home": return (115, false)
    case "end": return (119, false)
    case "pageup": return (116, false)
    case "pagedown": return (121, false)
    case "f1": return (122, false)
    case "f2": return (120, false)
    case "f3": return (99, false)
    case "f4": return (118, false)
    case "f5": return (96, false)
    case "f6": return (97, false)
    case "f7": return (98, false)
    case "f8": return (100, false)
    case "f9": return (101, false)
    case "f10": return (109, false)
    case "f11": return (103, false)
    case "f12": return (111, false)
    case "a": return (0, false)
    case "s": return (1, false)
    case "d": return (2, false)
    case "f": return (3, false)
    case "h": return (4, false)
    case "g": return (5, false)
    case "z": return (6, false)
    case "x": return (7, false)
    case "c": return (8, false)
    case "v": return (9, false)
    case "b": return (11, false)
    case "q": return (12, false)
    case "w": return (13, false)
    case "e": return (14, false)
    case "r": return (15, false)
    case "y": return (16, false)
    case "t": return (17, false)
    case "1": return (18, false)
    case "2": return (19, false)
    case "3": return (20, false)
    case "4": return (21, false)
    case "6": return (22, false)
    case "5": return (23, false)
    case "=", "equal", "plus": return (24, false)
    case "9": return (25, false)
    case "7": return (26, false)
    case "-", "minus": return (27, false)
    case "8": return (28, false)
    case "0": return (29, false)
    case "]": return (30, false)
    case "o": return (31, false)
    case "u": return (32, false)
    case "[": return (33, false)
    case "i": return (34, false)
    case "p": return (35, false)
    case "l": return (37, false)
    case "j": return (38, false)
    case "'": return (39, false)
    case "k": return (40, false)
    case ";": return (41, false)
    case "\\": return (42, false)
    case ",": return (43, false)
    case "/": return (44, false)
    case "n": return (45, false)
    case "m": return (46, false)
    case ".": return (47, false)
    case "`": return (50, false)
    default: return nil
    }
}

private func modifierFlag(for name: String) -> (flag: CGEventFlags, code: CGKeyCode)? {
    switch name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
    case "command", "cmd", "super", "meta": return (.maskCommand, 55)
    case "shift": return (.maskShift, 56)
    case "option", "alt": return (.maskAlternate, 58)
    case "control", "ctrl": return (.maskControl, 59)
    default: return nil
    }
}

private func postKey(code: CGKeyCode, flags: CGEventFlags = []) {
    if let down = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: true) {
        down.flags = flags
        down.setIntegerValueField(.eventSourceUserData, value: FLOW_EVENT_MARKER)
        down.post(tap: .cghidEventTap)
    }
    if let up = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: false) {
        up.flags = flags
        up.setIntegerValueField(.eventSourceUserData, value: FLOW_EVENT_MARKER)
        up.post(tap: .cghidEventTap)
    }
}

/// Opensky-compatible `macText` typing:
/// - `alone` (1 grapheme/event) when there are no control chars and text is short (<=60 graphemes)
///   or letterless (digits/operators like `123+456=`), because Calculator and non-NSTextInputClient
///   apps only read the first character of each CGEvent.
/// - Chunked mode (<=12 graphemes AND <=18 UTF-16 units) for long prose or control chars.
/// - Spaces & control chars never emit solo (avoids double-space-to-period & stray default buttons).
/// - Posts at `.cgSessionEventTap` with zeroed flags so HID takeover counters ignore Flow typing.
private func postChunkedUnicodeText(_ text: String) {
    let graphemes = Array(text)
    if graphemes.isEmpty { return }
    let hasControl = text.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
    let hasLetter = text.unicodeScalars.contains { CharacterSet.letters.contains($0) }
    let alone = !hasControl && (graphemes.count <= 60 || !hasLetter)
    let maxChunkChars = 12
    let maxChunkUtf16 = 18

    var chunks: [String] = []
    var current = ""
    var curChars = 0
    var curUtf16 = 0

    func flush() {
        if !current.isEmpty {
            chunks.append(current)
            current.removeAll(keepingCapacity: true)
            curChars = 0
            curUtf16 = 0
        }
    }

    for ch in graphemes {
        let s = String(ch)
        let units = s.utf16.count
        let isCtrl = s.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
        let isSpace = s == " "
        if alone {
            if isSpace && !chunks.isEmpty {
                chunks[chunks.count - 1].append(ch)
            } else if isSpace {
                current.append(ch)
                curChars += 1
                curUtf16 += units
            } else {
                flush()
                chunks.append(s)
            }
            continue
        }
        if isCtrl {
            if curUtf16 + units <= 20 && !current.isEmpty {
                current.append(ch)
                curUtf16 += units
                flush()
            } else if !chunks.isEmpty && chunks[chunks.count - 1].utf16.count + units <= 20 {
                chunks[chunks.count - 1].append(ch)
            } else {
                flush()
                chunks.append(s)
            }
            continue
        }
        if curChars >= maxChunkChars || (curUtf16 + units > maxChunkUtf16 && !current.isEmpty) {
            flush()
        }
        if units > 20 {
            // Stay within macOS 20 UTF-16 code-unit CGEvent limit.
            let scalarSlice = Array(s.utf16)
            var idx = 0
            while idx < scalarSlice.count {
                let end = min(scalarSlice.count, idx + 10)
                let piece = String(utf16CodeUnits: Array(scalarSlice[idx..<end]), count: end - idx)
                flush()
                chunks.append(piece)
                idx = end
            }
            continue
        }
        current.append(ch)
        curChars += 1
        curUtf16 += units
    }
    flush()

    let paceSec = alone ? 0.004 : 0.002
    for chunk in chunks {
        if isAborting.get() { break }
        let utf16 = Array(chunk.utf16)
        if let down = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true) {
            down.flags = []
            utf16.withUnsafeBufferPointer { buf in
                if let base = buf.baseAddress {
                    down.keyboardSetUnicodeString(stringLength: buf.count, unicodeString: base)
                }
            }
            down.setIntegerValueField(.eventSourceUserData, value: FLOW_EVENT_MARKER)
            down.post(tap: .cgSessionEventTap)
        }
        if let up = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: false) {
            up.flags = []
            utf16.withUnsafeBufferPointer { buf in
                if let base = buf.baseAddress {
                    up.keyboardSetUnicodeString(stringLength: buf.count, unicodeString: base)
                }
            }
            up.setIntegerValueField(.eventSourceUserData, value: FLOW_EVENT_MARKER)
            up.post(tap: .cgSessionEventTap)
        }
        Thread.sleep(forTimeInterval: paceSec)
    }
}

private func extractActionPoint(_ act: [String: Any], key: String = "target") -> CGPoint? {
    if let target = act[key] as? [String: Any] {
        if let pt = target["point"] as? [String: Any],
           let x = doubleVal(pt["x"]),
           let y = doubleVal(pt["y"]) {
            return CGPoint(x: x, y: y)
        }
        if let x = doubleVal(target["x"]), let y = doubleVal(target["y"]) {
            return CGPoint(x: x, y: y)
        }
    }
    if key == "target", let x = doubleVal(act["x"]), let y = doubleVal(act["y"]) {
        return CGPoint(x: x, y: y)
    }
    return nil
}

private func postClick(at pt: CGPoint, button: String, count: Int) {
    let downType: CGEventType = button == "right" ? .rightMouseDown : .leftMouseDown
    let upType: CGEventType = button == "right" ? .rightMouseUp : .leftMouseUp
    let cgBtn: CGMouseButton = button == "right" ? .right : .left
    let clicks = max(1, min(3, count))
    for i in 1...clicks {
        if let down = CGEvent(mouseEventSource: nil, mouseType: downType, mouseCursorPosition: pt, mouseButton: cgBtn) {
            down.setIntegerValueField(.mouseEventClickState, value: Int64(i))
            markAndPost(down)
        }
        if let up = CGEvent(mouseEventSource: nil, mouseType: upType, mouseCursorPosition: pt, mouseButton: cgBtn) {
            up.setIntegerValueField(.mouseEventClickState, value: Int64(i))
            markAndPost(up)
        }
    }
}

private func extractActionRef(_ act: [String: Any]) -> String? {
    if let r = stringVal(act["ref"]), !r.isEmpty { return r }
    if let t = act["target"] as? [String: Any], let r = stringVal(t["ref"]), !r.isEmpty { return r }
    return nil
}

private func resolveFocusedElement() -> AXUIElement? {
    let pid = frontmostAppPid()
    if pid > 0 {
        let appEl = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(appEl, 0.1)
        if let el = focusedElement(on: appEl).element {
            return el
        }
    }
    let sysWide = AXUIElementCreateSystemWide()
    AXUIElementSetMessagingTimeout(sysWide, 0.1)
    return focusedElement(on: sysWide).element
}

private func axElementCenter(_ el: AXUIElement) -> CGPoint? {
    let pos = axCopyAttribute(el, kAXPositionAttribute).value
    let sz = axCopyAttribute(el, kAXSizeAttribute).value
    guard let b = axBounds(position: pos, size: sz) else { return nil }
    return CGPoint(x: b.midX, y: b.midY)
}

private func axIsSettable(_ el: AXUIElement, _ attribute: String) -> Bool {
    var settable: DarwinBoolean = false
    let err = AXUIElementIsAttributeSettable(el, attribute as CFString, &settable)
    return err == .success && settable.boolValue
}

private func axPerformSelectText(
    element: AXUIElement,
    needle: String,
    selectAll: Bool,
    occurrence: String
) -> (ok: Bool, selectedText: String) {
    if isSecureElement(element) {
        return (false, "")
    }
    let valStr: String = {
        if let s = axCopyAttribute(element, kAXValueAttribute).value as? String { return s }
        if let n = axCopyAttribute(element, kAXValueAttribute).value as? NSNumber { return n.stringValue }
        return ""
    }()
    let utf16Len = valStr.utf16.count
    var cfRange = CFRange(location: 0, length: utf16Len)

    if !selectAll && !needle.isEmpty && needle != "*" {
        let nsStr = valStr as NSString
        let options: NSString.CompareOptions = occurrence == "first" ? [] : [.backwards]
        var found = nsStr.range(of: needle, options: options)
        if found.location == NSNotFound {
            var ciOpts = options
            ciOpts.insert(.caseInsensitive)
            found = nsStr.range(of: needle, options: ciOpts)
        }
        guard found.location != NSNotFound && found.length > 0 else {
            return (false, "")
        }
        cfRange = CFRange(location: found.location, length: found.length)
    }

    guard axIsSettable(element, kAXSelectedTextRangeAttribute) else {
        return (false, "")
    }
    guard let axVal = AXValueCreate(.cfRange, &cfRange) else {
        return (false, "")
    }
    let err = AXUIElementSetAttributeValue(element, kAXSelectedTextRangeAttribute as CFString, axVal)
    guard err == .success else {
        return (false, "")
    }
    var actualSelected = ""
    if let selStr = axCopyAttribute(element, kAXSelectedTextAttribute).value as? String {
        actualSelected = String(selStr.prefix(160))
    } else if !valStr.isEmpty {
        let nsStr = valStr as NSString
        if cfRange.location >= 0 && cfRange.location + cfRange.length <= nsStr.length {
            actualSelected = String(nsStr.substring(with: NSRange(location: cfRange.location, length: cfRange.length)).prefix(160))
        }
    }
    return (true, actualSelected)
}

private func handleActions(_ cmd: [String: Any], state: ControllerState) -> [String: Any] {
    let reqId = cmd["id"]
    if !AXIsProcessTrusted() && !CGPreflightPostEventAccess() {
        return errorResponse(id: reqId, code: "accessibility_denied", message: "Accessibility permission is required")
    }
    let rawActions = (cmd["actions"] as? [[String: Any]]) ?? []
    let glide = boolVal(cmd["glide"]) ?? true
    let restoreHome: CGPoint? = {
        guard let rc = cmd["restore_cursor"] as? [String: Any],
              let hx = doubleVal(rc["x"]),
              let hy = doubleVal(rc["y"]) else {
            return nil
        }
        return CGPoint(x: hx, y: hy)
    }()

    var results: [[String: Any]] = []
    var didMovePointer = false
    var didDrag = false
    var didChangeFocusOrClick = false
    var lastTarget: CGPoint?

    func restoreCursorIfNeeded() {
        if didMovePointer && !didDrag && !anyMouseButtonPressed(),
           let home = restoreHome,
           let target = lastTarget {
            let now = currentCursorLocation()
            let dx = clamp(now.x - target.x, low: -handDeltaMaxPt, high: handDeltaMaxPt)
            let dy = clamp(now.y - target.y, low: -handDeltaMaxPt, high: handDeltaMaxPt)
            postMouseMove(to: CGPoint(x: home.x + dx, y: home.y + dy))
        }
    }

    func settleFocusIfNeeded() {
        if didChangeFocusOrClick {
            Thread.sleep(forTimeInterval: 0.045)
            didChangeFocusOrClick = false
        }
    }

    func abortedResponse() -> [String: Any] {
        releaseModifiers()
        return errorResponse(id: reqId, code: "aborted", message: "Controller is shutting down")
    }

    func takeoverResponse() -> [String: Any] {
        releaseModifiers()
        var out: [String: Any] = [
            "ok": false,
            "takeover": true,
            "reason": "pointer_drift",
        ]
        if let reqId = reqId { out["id"] = reqId }
        return out
    }

    for act in rawActions {
        if isAborting.get() { return abortedResponse() }
        let name = (stringVal(act["action"]) ?? "").lowercased()
        switch name {
        case "move_pointer", "move":
            if let pt = extractActionPoint(act) {
                if !glideCursor(to: pt, enabled: glide) { return takeoverResponse() }
                didMovePointer = true
                lastTarget = pt
                results.append(["action": name, "dispatched": true])
            } else {
                results.append(["action": name, "dispatched": false])
            }

        case "click", "double_click", "right_click":
            if let pt = extractActionPoint(act) {
                if !glideCursor(to: pt, enabled: glide) { return takeoverResponse() }
                if isAborting.get() { return abortedResponse() }
                let count = name == "double_click" ? 2 : (intVal(act["count"]) ?? 1)
                let button = name == "right_click" ? "right" : (stringVal(act["button"]) ?? "left").lowercased()
                postClick(at: pt, button: button, count: count)
                didMovePointer = true
                didChangeFocusOrClick = true
                lastTarget = pt
                results.append(["action": name, "dispatched": true])
            } else if let r = extractActionRef(act), let el = state.axElement(for: r) {
                if let pt = axElementCenter(el) {
                    if !glideCursor(to: pt, enabled: glide) { return takeoverResponse() }
                    if isAborting.get() { return abortedResponse() }
                    let count = name == "double_click" ? 2 : (intVal(act["count"]) ?? 1)
                    let button = name == "right_click" ? "right" : (stringVal(act["button"]) ?? "left").lowercased()
                    postClick(at: pt, button: button, count: count)
                    didMovePointer = true
                    didChangeFocusOrClick = true
                    lastTarget = pt
                    results.append(["action": name, "dispatched": true])
                } else if name == "click" {
                    let err = AXUIElementPerformAction(el, kAXPressAction as CFString)
                    if err == .success { didChangeFocusOrClick = true }
                    results.append(["action": name, "dispatched": err == .success])
                } else {
                    results.append(["action": name, "dispatched": false])
                }
            } else {
                results.append(["action": name, "dispatched": false])
            }

        case "focus":
            if let r = extractActionRef(act), let el = state.axElement(for: r) {
                let err = AXUIElementSetAttributeValue(el, kAXFocusedAttribute as CFString, kCFBooleanTrue)
                if err == .success { didChangeFocusOrClick = true }
                results.append(["action": name, "dispatched": err == .success])
            } else {
                results.append(["action": name, "dispatched": false])
            }

        case "drag":
            let startPt = extractActionPoint(act, key: "target")
            let endPt = extractActionPoint(act, key: "to")
            if let s = startPt, let e = endPt {
                if !glideCursor(to: s, enabled: glide) { return takeoverResponse() }
                if isAborting.get() { return abortedResponse() }
                if let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: s, mouseButton: .left) {
                    markAndPost(down)
                }
                let ok = glideCursor(to: e, enabled: true, dragging: true)
                let releasePt = ok ? e : currentCursorLocation()
                if let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: releasePt, mouseButton: .left) {
                    markAndPost(up)
                }
                if !ok { return isAborting.get() ? abortedResponse() : takeoverResponse() }
                didMovePointer = true
                didDrag = true
                didChangeFocusOrClick = true
                lastTarget = e
                results.append(["action": name, "dispatched": true])
            } else {
                results.append(["action": name, "dispatched": false])
            }

        case "type_text":
            settleFocusIfNeeded()
            let targetEl: AXUIElement? = {
                if let r = extractActionRef(act) { return state.axElement(for: r) }
                return nil
            }()
            if let el = targetEl {
                if isSecureElement(el) {
                    restoreCursorIfNeeded()
                    var out: [String: Any] = [
                        "ok": false,
                        "blocked_secure_field": true,
                        "error": "Blocked typing into secure field",
                    ]
                    if let reqId = reqId { out["id"] = reqId }
                    return out
                }
                _ = AXUIElementSetAttributeValue(el, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            }
            if isFocusedFieldSecure() {
                restoreCursorIfNeeded()
                var out: [String: Any] = [
                    "ok": false,
                    "blocked_secure_field": true,
                    "error": "Blocked typing into secure field",
                ]
                if let reqId = reqId { out["id"] = reqId }
                return out
            }
            if isAborting.get() { return abortedResponse() }
            let text = stringVal(act["text"]) ?? ""
            if !text.isEmpty {
                var insertedViaAX = false
                if let el = targetEl, axIsSettable(el, kAXSelectedTextAttribute) {
                    if AXUIElementSetAttributeValue(el, kAXSelectedTextAttribute as CFString, text as CFString) == .success {
                        insertedViaAX = true
                    }
                }
                if !insertedViaAX {
                    postChunkedUnicodeText(text)
                }
            }
            results.append(["action": name, "dispatched": true])

        case "set_text":
            settleFocusIfNeeded()
            let targetEl: AXUIElement? = {
                if let r = extractActionRef(act) { return state.axElement(for: r) }
                return resolveFocusedElement()
            }()
            if let el = targetEl, isSecureElement(el) {
                restoreCursorIfNeeded()
                var out: [String: Any] = [
                    "ok": false,
                    "blocked_secure_field": true,
                    "error": "Blocked setting text in secure field",
                ]
                if let reqId = reqId { out["id"] = reqId }
                return out
            }
            if isFocusedFieldSecure() {
                restoreCursorIfNeeded()
                var out: [String: Any] = [
                    "ok": false,
                    "blocked_secure_field": true,
                    "error": "Blocked setting text in secure field",
                ]
                if let reqId = reqId { out["id"] = reqId }
                return out
            }
            if isAborting.get() { return abortedResponse() }
            let text = stringVal(act["text"]) ?? ""
            var ok = false
            if let el = targetEl {
                _ = AXUIElementSetAttributeValue(el, kAXFocusedAttribute as CFString, kCFBooleanTrue)
                if axIsSettable(el, kAXValueAttribute) {
                    let err = AXUIElementSetAttributeValue(el, kAXValueAttribute as CFString, text as CFString)
                    if err == .success {
                        ok = true
                    }
                }
                if !ok && axIsSettable(el, kAXSelectedTextRangeAttribute) {
                    let selAll = axPerformSelectText(element: el, needle: "", selectAll: true, occurrence: "last")
                    if selAll.ok {
                        postChunkedUnicodeText(text)
                        ok = true
                    }
                }
            }
            results.append(["action": name, "dispatched": ok])

        case "select_text":
            settleFocusIfNeeded()
            let targetEl: AXUIElement? = {
                if let r = extractActionRef(act) { return state.axElement(for: r) }
                return resolveFocusedElement()
            }()
            guard let el = targetEl else {
                results.append(["action": name, "dispatched": false])
                restoreCursorIfNeeded()
                var out: [String: Any] = [
                    "ok": false,
                    "code": "select_text_failed",
                    "dispatched": false,
                    "error": "Could not resolve element for select_text; stopped batch",
                    "results": results,
                ]
                if let reqId = reqId { out["id"] = reqId }
                return out
            }
            if isSecureElement(el) || isFocusedFieldSecure() {
                restoreCursorIfNeeded()
                var out: [String: Any] = [
                    "ok": false,
                    "blocked_secure_field": true,
                    "error": "Blocked selecting text in secure field",
                ]
                if let reqId = reqId { out["id"] = reqId }
                return out
            }
            let needle = stringVal(act["text"]) ?? ""
            let selectAll = (boolVal(act["select_all"]) ?? false) || needle.isEmpty || needle == "*"
            let occurrence = (stringVal(act["occurrence"]) ?? "last").lowercased()
            let res = axPerformSelectText(element: el, needle: needle, selectAll: selectAll, occurrence: occurrence)
            results.append(["action": name, "dispatched": res.ok, "selected_text": res.selectedText])
            if !res.ok {
                restoreCursorIfNeeded()
                var out: [String: Any] = [
                    "ok": false,
                    "code": "select_text_failed",
                    "dispatched": false,
                    "error": "select_text failed; stopped batch",
                    "results": results,
                ]
                if let reqId = reqId { out["id"] = reqId }
                return out
            }

        case "key_press":
            settleFocusIfNeeded()
            if isFocusedFieldSecure() {
                restoreCursorIfNeeded()
                var out: [String: Any] = [
                    "ok": false,
                    "blocked_secure_field": true,
                    "error": "Blocked key press in secure field",
                ]
                if let reqId = reqId { out["id"] = reqId }
                return out
            }
            if isAborting.get() { return abortedResponse() }
            let keyName = stringVal(act["key"]) ?? ""
            if let mapped = keyCodeForName(keyName) {
                let flags: CGEventFlags = mapped.shift ? .maskShift : []
                postKey(code: mapped.code, flags: flags)
                results.append(["action": name, "dispatched": true])
            } else {
                results.append(["action": name, "dispatched": false])
            }

        case "hotkey":
            settleFocusIfNeeded()
            let keys = (act["keys"] as? [Any])?.compactMap { stringVal($0) } ?? []
            var flags: CGEventFlags = []
            var mods: [(flag: CGEventFlags, code: CGKeyCode)] = []
            var primary: String?
            for k in keys {
                if let m = modifierFlag(for: k) {
                    flags.insert(m.flag)
                    mods.append(m)
                } else {
                    primary = k
                }
            }
            if let p = primary, let mapped = keyCodeForName(p) {
                let isPaste = flags.contains(.maskCommand) && p.lowercased() == "v"
                if isFocusedFieldSecure() {
                    restoreCursorIfNeeded()
                    var out: [String: Any] = [
                        "ok": false,
                        "blocked_secure_field": true,
                        "error": isPaste ? "Blocked pasting into secure field" : "Blocked hotkey in secure field",
                    ]
                    if let reqId = reqId { out["id"] = reqId }
                    return out
                }
                if isAborting.get() { return abortedResponse() }
                for m in mods {
                    if let d = CGEvent(keyboardEventSource: nil, virtualKey: m.code, keyDown: true) {
                        d.flags = flags
                        markAndPost(d)
                    }
                }
                postKey(code: mapped.code, flags: flags)
                for m in mods.reversed() {
                    if let u = CGEvent(keyboardEventSource: nil, virtualKey: m.code, keyDown: false) {
                        u.flags = []
                        markAndPost(u)
                    }
                }
                results.append(["action": name, "dispatched": true])
            } else {
                results.append(["action": name, "dispatched": false])
            }

        case "scroll":
            if let pt = extractActionPoint(act) {
                postMouseMove(to: pt)
                didMovePointer = true
                lastTarget = pt
            }
            let dir = (stringVal(act["direction"]) ?? "down").lowercased()
            let amount = Int32(max(1, min(50, intVal(act["amount"]) ?? 5)))
            var wheel1: Int32 = 0
            var wheel2: Int32 = 0
            switch dir {
            case "up": wheel1 = amount
            case "down": wheel1 = -amount
            case "left": wheel2 = amount
            case "right": wheel2 = -amount
            default: wheel1 = -amount
            }
            if let ev = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 2, wheel1: wheel1, wheel2: wheel2, wheel3: 0) {
                markAndPost(ev)
                results.append(["action": name, "dispatched": true])
            } else {
                results.append(["action": name, "dispatched": false])
            }

        case "press":
            let ref: String? = {
                if let r = stringVal(act["ref"]) { return r }
                if let t = act["target"] as? [String: Any], let r = stringVal(t["ref"]) { return r }
                return nil
            }()
            if let r = ref, let el = state.axElement(for: r) {
                let err = AXUIElementPerformAction(el, kAXPressAction as CFString)
                results.append(["action": name, "dispatched": err == .success])
            } else {
                results.append(["action": name, "dispatched": false])
            }

        default:
            results.append(["action": name, "dispatched": false])
        }
    }

    // Hand-delta preserve cursor restoration
    restoreCursorIfNeeded()

    var resp: [String: Any] = ["ok": true, "results": results]
    if let reqId = reqId { resp["id"] = reqId }
    return resp
}

private func handleAxWindows(_ cmd: [String: Any]) -> [String: Any] {
    let listing = listOnScreenWindows()
    var resp: [String: Any] = [
        "ok": true,
        "roots": listing.roots,
        "front_window": listing.frontWindow ?? [:],
    ]
    if let reqId = cmd["id"] { resp["id"] = reqId }
    return resp
}

private let axBatchAttrs: [String] = [
    kAXRoleAttribute,
    kAXSubroleAttribute,
    kAXTitleAttribute,
    kAXDescriptionAttribute,
    kAXValueAttribute,
    kAXPositionAttribute,
    kAXSizeAttribute,
    kAXFocusedAttribute,
    kAXChildrenAttribute,
    kAXSelectedTextAttribute,
    kAXEnabledAttribute,
    kAXSelectedAttribute,
]

private let interactiveAxRoles: Set<String> = [
    "AXButton", "AXTextField", "AXSecureTextField", "AXTextArea", "AXCheckBox",
    "AXRadioButton", "AXPopUpButton", "AXComboBox", "AXMenuButton", "AXMenuItem",
    "AXLink", "AXTab", "AXSlider", "AXDisclosureTriangle", "AXIncrementor",
    "AXColorWell", "AXSearchField",
]

private func handleAxSnapshot(_ cmd: [String: Any], state: ControllerState) -> [String: Any] {
    let reqId = cmd["id"]
    guard AXIsProcessTrusted() else {
        return errorResponse(id: reqId, code: "accessibility_denied", message: "Accessibility permission is required")
    }
    let maxNodes = max(1, min(maxAxNodesCap, intVal(cmd["max_nodes"]) ?? maxAxNodesCap))
    let listing = listOnScreenWindows()
    var targetWindow = listing.frontWindow
    if let pid = intVal(cmd["pid"]), pid > 0 {
        if let found = listing.roots.first(where: { intVal($0["pid"]) == pid }) {
            targetWindow = found
        }
    } else if let rid = stringVal(cmd["root_id"]), !rid.isEmpty {
        if let found = listing.roots.first(where: { stringVal($0["root_id"]) == rid }) {
            targetWindow = found
        }
    }

    guard let front = targetWindow, let pid = intVal(front["pid"]), pid > 0 else {
        var resp: [String: Any] = ["ok": true, "outline": [], "front_window": [:]]
        if let reqId = reqId { resp["id"] = reqId }
        return resp
    }

    if axSnapshotConcurrencySem.wait(timeout: .now() + .milliseconds(25)) == .timedOut {
        return errorResponse(id: reqId, code: "ax_busy", message: "Accessibility snapshot queue busy")
    }

    let outlineBox = LockedBox<[[String: Any]]>([])
    let refsBox = LockedBox<[String: AXUIElement]>([:])
    let doneSem = DispatchSemaphore(value: 0)
    let deadline = DispatchTime.now() + .milliseconds(axSnapshotTimeoutMs)

    axSnapshotQueue.async {
        defer { axSnapshotConcurrencySem.signal() }
        let appEl = AXUIElementCreateApplication(pid_t(pid))
        AXUIElementSetMessagingTimeout(appEl, 0.2)
        var rootEl: AXUIElement = appEl
        if let winVal = axCopyAttribute(appEl, kAXFocusedWindowAttribute).value,
           CFGetTypeID(winVal) == AXUIElementGetTypeID() {
            rootEl = winVal as! AXUIElement
        } else if let winVal = axCopyAttribute(appEl, kAXMainWindowAttribute).value,
                  CFGetTypeID(winVal) == AXUIElementGetTypeID() {
            rootEl = winVal as! AXUIElement
        }
        AXUIElementSetMessagingTimeout(rootEl, 0.2)

        var queue: [(el: AXUIElement, depth: Int)] = [(rootEl, 0)]
        var qIdx = 0
        var nextRef = 1
        var collected: [[String: Any]] = []
        var refMap: [String: AXUIElement] = [:]
        let cfAttrs = axBatchAttrs as CFArray

        while qIdx < queue.count && collected.count < maxNodes {
            if DispatchTime.now() >= deadline { break }
            let current = queue[qIdx]
            qIdx += 1

            var valuesRef: CFArray?
            let err = AXUIElementCopyMultipleAttributeValues(current.el, cfAttrs, AXCopyMultipleAttributeOptions(rawValue: 0), &valuesRef)
            if err != .success { continue }
            guard let vals = valuesRef as? [Any], vals.count == axBatchAttrs.count else { continue }

            func attrVal(_ idx: Int) -> CFTypeRef? {
                let raw = vals[idx] as AnyObject
                if CFGetTypeID(raw) == AXValueGetTypeID() {
                    var axErr: AXError = .success
                    if AXValueGetType(raw as! AXValue) == .axError {
                        AXValueGetValue(raw as! AXValue, .axError, &axErr)
                        return nil
                    }
                }
                return raw
            }

            let role = axString(attrVal(0))
            let subrole = axString(attrVal(1))
            let title = axString(attrVal(2))
            let desc = axString(attrVal(3))
            let isSecure = (role == "AXSecureTextField") || subrole.lowercased().contains("securetextfield")
            let focused = axBool(attrVal(7))
            let rawVal = attrVal(4)
            let valStr: String
            if isSecure {
                valStr = "[REDACTED]"
            } else if let s = rawVal as? String {
                let cap = (focused && (role == "AXTextArea" || role == "AXTextField")) ? 500 : 160
                valStr = String(s.prefix(cap))
            } else if let n = rawVal as? NSNumber {
                valStr = n.stringValue
            } else {
                valStr = ""
            }
            let bounds = axBounds(position: attrVal(5), size: attrVal(6))
            let children = attrVal(8) as? [AXUIElement] ?? []
            let rawSelText = attrVal(9)
            let selTextStr: String
            if isSecure {
                selTextStr = ""
            } else if let s = rawSelText as? String {
                selTextStr = String(s.prefix(120))
            } else {
                selTextStr = ""
            }
            let enabledVal = attrVal(10)
            let enabled = enabledVal == nil ? true : axBool(enabledVal)
            let selectedVal = attrVal(11)
            let hasSelected = selectedVal != nil
            let selected = hasSelected ? axBool(selectedVal) : false

            let hasLabel = !title.isEmpty || !desc.isEmpty || !valStr.isEmpty
            if interactiveAxRoles.contains(role) || (focused && bounds != nil) || (current.depth <= 2 && hasLabel && bounds != nil) {
                let ref = "c\(nextRef)"
                nextRef += 1
                refMap[ref] = current.el
                var node: [String: Any] = [
                    "ref": ref,
                    "role": role,
                    "subrole": subrole,
                    "name": title.isEmpty ? desc : title,
                    "description": desc,
                    "focused": focused,
                    "enabled": enabled,
                ]
                if hasSelected {
                    node["selected"] = selected
                }
                if !valStr.isEmpty {
                    node["value"] = valStr
                }
                if !selTextStr.isEmpty {
                    node["selected_text"] = selTextStr
                }
                if let b = bounds {
                    node["bounds"] = [
                        "x": Double(b.origin.x),
                        "y": Double(b.origin.y),
                        "width": Double(b.size.width),
                        "height": Double(b.size.height),
                    ]
                }
                collected.append(node)
            }

            if current.depth < 10 && queue.count < 600 {
                for child in children {
                    queue.append((child, current.depth + 1))
                }
            }
        }

        outlineBox.set(collected)
        refsBox.set(refMap)
        doneSem.signal()
    }

    _ = doneSem.wait(timeout: deadline)
    state.replaceAxRefs(refsBox.get())

    var resp: [String: Any] = [
        "ok": true,
        "state_id": UUID().uuidString,
        "outline": outlineBox.get(),
        "front_window": front,
    ]
    if let reqId = reqId { resp["id"] = reqId }
    return resp
}

private func handleAxPress(_ cmd: [String: Any], state: ControllerState) -> [String: Any] {
    let reqId = cmd["id"]
    guard let ref = stringVal(cmd["ref"]), !ref.isEmpty else {
        return errorResponse(id: reqId, code: "missing_ref", message: "Missing AX element ref")
    }
    guard let el = state.axElement(for: ref) else {
        return errorResponse(id: reqId, code: "unknown_ref", message: "Unknown AX element ref: \(ref)")
    }
    let err = AXUIElementPerformAction(el, kAXPressAction as CFString)
    var resp: [String: Any] = [
        "ok": err == .success,
        "dispatched": err == .success,
        "ax_error": Int(err.rawValue),
    ]
    if let reqId = reqId { resp["id"] = reqId }
    return resp
}

private func decodeBase64CGImage(_ b64: String) -> CGImage? {
    guard let data = Data(base64Encoded: b64),
          let src = CGImageSourceCreateWithData(data as CFData, nil) else {
        return nil
    }
    return CGImageSourceCreateImageAtIndex(src, 0, nil)
}

private func handleOCR(_ cmd: [String: Any]) -> [String: Any] {
    let reqId = cmd["id"]
    guard let b64 = stringVal(cmd["base64"]), !b64.isEmpty,
          let cgImage = decodeBase64CGImage(b64) else {
        return errorResponse(id: reqId, code: "invalid_image", message: "Could not decode base64 image for OCR")
    }
    let level = (stringVal(cmd["level"]) ?? "fast").lowercased()
    let itemsBox = LockedBox<[[String: Any]]>([])
    let sem = DispatchSemaphore(value: 0)

    DispatchQueue.global(qos: .userInteractive).async {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = level == "accurate" ? .accurate : .fast
        request.usesLanguageCorrection = (level == "accurate")
        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        do {
            try handler.perform([request])
            var items: [[String: Any]] = []
            for obs in request.results ?? [] {
                guard let top = obs.topCandidates(1).first else { continue }
                let bb = obs.boundingBox
                let x = bb.origin.x * 1000.0
                let y = (1.0 - bb.origin.y - bb.size.height) * 1000.0
                let w = bb.size.width * 1000.0
                let h = bb.size.height * 1000.0
                items.append([
                    "text": top.string,
                    "x": Double(x),
                    "y": Double(y),
                    "w": Double(w),
                    "h": Double(h),
                ])
            }
            itemsBox.set(items)
        } catch {
            // Return empty items on Vision error.
        }
        sem.signal()
    }

    _ = sem.wait(timeout: .now() + .milliseconds(ocrTimeoutMs))
    var resp: [String: Any] = ["ok": true, "items": itemsBox.get()]
    if let reqId = reqId { resp["id"] = reqId }
    return resp
}

private func handleCopyRegion(_ cmd: [String: Any]) -> [String: Any] {
    let reqId = cmd["id"]
    guard let b64 = stringVal(cmd["base64"]), !b64.isEmpty,
          let cgImage = decodeBase64CGImage(b64) else {
        return errorResponse(id: reqId, code: "invalid_image", message: "Could not decode base64 image for copy_region")
    }
    let imgW = CGFloat(cgImage.width)
    let imgH = CGFloat(cgImage.height)
    let x1n = max(0.0, min(1000.0, doubleVal(cmd["x1"]) ?? 0.0))
    let y1n = max(0.0, min(1000.0, doubleVal(cmd["y1"]) ?? 0.0))
    let x2n = max(0.0, min(1000.0, doubleVal(cmd["x2"]) ?? 1000.0))
    let y2n = max(0.0, min(1000.0, doubleVal(cmd["y2"]) ?? 1000.0))

    let leftN = min(x1n, x2n)
    let rightN = max(x1n, x2n)
    let topN = min(y1n, y2n)
    let bottomN = max(y1n, y2n)

    let px = floor(CGFloat(leftN / 1000.0) * imgW)
    let py = floor(CGFloat(topN / 1000.0) * imgH)
    let pw = max(1.0, min(imgW - px, ceil(CGFloat((rightN - leftN) / 1000.0) * imgW)))
    let ph = max(1.0, min(imgH - py, ceil(CGFloat((bottomN - topN) / 1000.0) * imgH)))

    guard let cropped = cgImage.cropping(to: CGRect(x: px, y: py, width: pw, height: ph)),
          let encoded = encodeCGImage(cropped, format: "png", quality: 1.0) else {
        return errorResponse(id: reqId, code: "crop_failed", message: "Could not crop image region")
    }
    let pb = NSPasteboard.general
    pb.clearContents()
    let wrote = pb.setData(encoded.data, forType: .png)
    var resp: [String: Any] = ["ok": wrote]
    if let reqId = reqId { resp["id"] = reqId }
    if !wrote {
        resp["error"] = "Failed to write PNG to pasteboard"
    }
    return resp
}

// MARK: - Entry Point

@main
struct FlowNocaCtrl {
    static func main() {
        signal(SIGPIPE, SIG_IGN)
        signal(SIGTERM, SIG_IGN)
        signal(SIGINT, SIG_IGN)

        let sigQueue = DispatchQueue(label: "dev.samartomar.flow.noca-ctrl.signals")
        let termSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: sigQueue)
        termSource.setEventHandler {
            isAborting.set(true)
            releaseModifiers()
            _exit(0)
        }
        termSource.resume()

        let intSource = DispatchSource.makeSignalSource(signal: SIGINT, queue: sigQueue)
        intSource.setEventHandler {
            isAborting.set(true)
            releaseModifiers()
            _exit(0)
        }
        intSource.resume()

        let state = ControllerState()
        while let line = readLine(strippingNewline: true) {
            if line.isEmpty { continue }
            guard let data = line.data(using: .utf8),
                  let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
                emitJSON(errorResponse(id: nil, code: "invalid_json", message: "Expected JSON object"))
                continue
            }
            let reqId = obj["id"]
            let cmd = (obj["cmd"] as? String) ?? ""
            switch cmd {
            case "health":
                let resp: [String: Any] = [
                    "ok": true,
                    "screen_access": CGPreflightScreenCaptureAccess(),
                    "ax_trusted": AXIsProcessTrusted(),
                    "post_access": CGPreflightPostEventAccess(),
                ]
                var out = resp
                if let reqId = reqId { out["id"] = reqId }
                emitJSON(out)
            case "capture":
                emitJSON(handleCapture(obj, state: state))
            case "actions":
                emitJSON(handleActions(obj, state: state))
            case "release_modifiers":
                releaseModifiers()
                var resp: [String: Any] = ["ok": true]
                if let reqId = reqId { resp["id"] = reqId }
                emitJSON(resp)
            case "ax_windows":
                emitJSON(handleAxWindows(obj))
            case "ax_snapshot":
                emitJSON(handleAxSnapshot(obj, state: state))
            case "ax_press":
                emitJSON(handleAxPress(obj, state: state))
            case "ocr":
                emitJSON(handleOCR(obj))
            case "copy_region":
                emitJSON(handleCopyRegion(obj))
            case "quit":
                releaseModifiers()
                var resp: [String: Any] = ["ok": true]
                if let reqId = reqId { resp["id"] = reqId }
                emitJSON(resp)
                exit(0)
            default:
                emitJSON(errorResponse(id: reqId, code: "unknown_cmd", message: "Unknown command: \(cmd)"))
            }
        }
        releaseModifiers()
        _ = termSource
        _ = intSource
    }
}
