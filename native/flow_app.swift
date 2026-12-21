//  flow_app.swift — Flow.app's own process on a Mac (docs/mac-app-plan.md, Phases 1-2).
//
//  macOS charges every permission to the *responsible* app. Run from a terminal, that is
//  Terminal, or Claude's hidden helper, and nothing ever asks. This process is the app
//  macOS sees instead: LaunchServices starts it from Flow.app, and the Python core it
//  starts is charged to Flow. Measured on the M5 Pro, macOS 27.2.1 (2026-12-08): a
//  child of an ad-hoc signed app opened with `open` read the microphone as
//  "undetermined" (a new app nobody had granted), while the same check from Claude's
//  shell read "authorized" (Claude's grant).
//
//  What it owns, and nothing more:
//      - the five-state menu-bar health light and its drawn menus, with Notification
//        Center alerts and crash supervision; notes, Paste last, pill/draft/pin controls,
//        microphone settings, hour hide, Settings and Quit. The pill stays off
//        screen under Flow.app unless a panel needs it or it is asked for (2026-12-08)
//      - asking for the three permissions, once, in order, while someone is watching
//      - starting and stopping the Python core, `<repo>/.venv/bin/python -m flow`
//
//  **This is the one place Flow asks.** `flow_keys.swift` only preflights, so a test run
//  from a terminal never raises a dialog; that rule stays. The request calls below run
//  only from the setup sequence, before the core starts.
//
//  The core is told it runs under Flow.app by `FLOW_APP=1`. Commands go to its stdin, one
//  a line: `open-home [page]`, `open-notes`, `paste-last`, `show-pill`, `hide-pill`,
//  `toggle-draft`, `hide-hour`, `pin`, `mode <dictate|refine|converse>`, `quit`. It answers
//  on stdout with lines that start `@flow-app ` (`mode <m>`, `last 0|1`,
//  `last-text <base64>`, `status <base64>`, `draft 0|1`, `fn 0|1`,
//  `state idle|listening|speaking`, `health <state>`, `failure`/`fixed <code>`,
//  `ok`/`fail <id>`, `pill 0|1`,
//  `pin <app>|-`, `target <app>|-`, `ready`); everything else goes to
//  ~/.flow/flow-app.log.
//
//  **A rebuild keeps the grants** when `scripts/build_mac_app.py` signs with Flow's own
//  certificate, because macOS then knows Flow by that certificate and not by its code.
//  When a build comes up without them anyway (an ad-hoc build, a new certificate), the
//  old build's switches are still in System Settings, look on and do nothing. So a new
//  build that lost a permission the last one had clears Flow's own entry for it
//  (`tccutil reset`, which needs no password and touches no other app) and runs the
//  setup again: the person only switches Flow on, as for any Mac app
//  (`clearStaleGrants`). One the person switched off stays off.
//
//  Build: `uv run python scripts/build_mac_app.py` (swiftc, Flow's own certificate, no
//  account).

import AVFoundation
import AppKit
import ApplicationServices
import CryptoKit
import Darwin
import Security
import WebKit
import UserNotifications

let flowHome = NSHomeDirectory() + "/.flow"
let logPath = flowHome + "/flow-app.log"
let configPath = flowHome + "/flow-app.json"
let pane = "x-apple.systempreferences:com.apple.preference.security?"
let micPane = pane + "Privacy_Microphone"
let listenPane = pane + "Privacy_ListenEvent"
let axPane = pane + "Privacy_Accessibility"
let keyboardPane = "x-apple.systempreferences:com.apple.Keyboard-Settings.extension"

func open(_ url: String) {
    if let u = URL(string: url) { NSWorkspace.shared.open(u) }
}

func decoded(_ value: String) -> String {
    guard let data = Data(base64Encoded: value) else { return "" }
    return String(data: data, encoding: .utf8) ?? ""
}

/// Where the repository is, written by `scripts/build_mac_app.py` beside the profile and
/// kept out of the bundle: anything inside the bundle is part of its signature, so a
/// moved checkout would otherwise cost every grant.
func repoPath() -> String? {
    guard let data = FileManager.default.contents(atPath: configPath),
          let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let repo = obj["repo"] as? String else { return nil }
    return repo
}

enum Access { case on, off, notAsked }

func micAccess() -> Access {
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: return .on
    case .notDetermined: return .notAsked
    default: return .off
    }
}
func listenAccess() -> Access { CGPreflightListenEventAccess() ? .on : .off }
func axAccess() -> Access { AXIsProcessTrusted() ? .on : .off }

/// Whether Keyboard > "Press fn key to" is Do Nothing (0). Absent means the default,
/// which shows the emoji picker or starts dictation on a Fn hold.
func fnIsFlows() -> Bool {
    UserDefaults(suiteName: "com.apple.HIToolbox")?.object(forKey: "AppleFnUsageType") as? Int == 0
}

/// This build, by its executable's hash: what tells a new build from the one the
/// permissions were last set up for.
func buildID() -> String {
    guard let url = Bundle.main.executableURL,
          let data = try? Data(contentsOf: url) else { return "" }
    return SHA256.hash(data: data).prefix(8).map { String(format: "%02x", $0) }.joined()
}

/// The permissions that are on now, by `tccutil`'s names.
func grantedNow() -> [String] {
    var on: [String] = []
    if micAccess() == .on { on.append("Microphone") }
    if listenAccess() == .on { on.append("ListenEvent") }
    if axAccess() == .on { on.append("Accessibility") }
    return on
}

/// Remember what is on, so a later build knows what it lost (`clearStaleGrants`).
func noteGranted() { UserDefaults.standard.set(grantedNow(), forKey: "granted") }

/// A new build that lost a permission the last one had: clear Flow's stale entry for it
/// and ask again. Only what was on before and is off now: one the person switched off
/// stays off, whatever the build (review, 2026-12-09). A launcher from before this record
/// (setup ran, no build noted) takes every missing one, once.
func clearStaleGrants() {
    let defaults = UserDefaults.standard
    let build = buildID()
    let known = defaults.string(forKey: "build")
    defaults.set(build, forKey: "build")
    defer { noteGranted() }
    guard known != build, known != nil || defaults.bool(forKey: "asked") else { return }
    let now = grantedNow()
    let before = defaults.stringArray(forKey: "granted")
        ?? ["Microphone", "ListenEvent", "Accessibility"]
    let lost = before.filter { !now.contains($0) }
    guard !lost.isEmpty else { return }
    // A microphone macOS has not asked about yet needs only the asking, not a reset.
    for service in lost where !(service == "Microphone" && micAccess() == .notAsked) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/tccutil")
        p.arguments = ["reset", service, Bundle.main.bundleIdentifier ?? "dev.samartomar.flow"]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try? p.run()
        p.waitUntilExit()
    }
    defaults.set(false, forKey: "asked")
}

final class Core {
    var process: Process?
    var input: FileHandle?
    var onLine: (String) -> Void = { _ in }
    var onExit: (Int32) -> Void = { _ in }
    private var pending = Data()
    private var pendingReplies: Set<String> = []
    private var queuedRequests: [String] = []
    private(set) var ready = false
    private var ipcNonce = ""
    var onSend: ((String) -> Void)?

    private func openPrivateLog() -> FileHandle? {
        var dirSt = Darwin.stat()
        if Darwin.lstat(flowHome, &dirSt) == 0 {
            guard (dirSt.st_mode & S_IFMT) == S_IFDIR, dirSt.st_uid == Darwin.getuid() else {
                return nil
            }
            if (dirSt.st_mode & 0o077) != 0 {
                _ = Darwin.chmod(flowHome, 0o700)
            }
        } else {
            do {
                try FileManager.default.createDirectory(
                    atPath: flowHome,
                    withIntermediateDirectories: true,
                    attributes: [.posixPermissions: 0o700]
                )
            } catch {
                return nil
            }
            guard Darwin.lstat(flowHome, &dirSt) == 0,
                  (dirSt.st_mode & S_IFMT) == S_IFDIR,
                  dirSt.st_uid == Darwin.getuid() else {
                return nil
            }
        }
        var logSt = Darwin.stat()
        if Darwin.lstat(logPath, &logSt) == 0 {
            guard (logSt.st_mode & S_IFMT) == S_IFREG else {
                return nil
            }
            if logSt.st_size > 1_000_000 {
                _ = Darwin.unlink(logPath)
            }
        }
        let fd = Darwin.open(logPath, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { return nil }
        var fst = Darwin.stat()
        guard Darwin.fstat(fd, &fst) == 0,
              (fst.st_mode & S_IFMT) == S_IFREG,
              fst.st_uid == Darwin.getuid() else {
            _ = Darwin.close(fd)
            return nil
        }
        if (fst.st_mode & 0o077) != 0 {
            _ = Darwin.fchmod(fd, 0o600)
        }
        return FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    }

    private static func makeNonce() -> String {
        var bytes = [UInt8](repeating: 0, count: 16)
        if SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess {
            return bytes.map { String(format: "%02x", $0) }.joined()
        }
        var rng = SystemRandomNumberGenerator()
        return String(format: "%016llx%016llx", rng.next(), rng.next())
    }

    func start(repo: String) -> String? {
        pending.removeAll()
        pendingReplies.removeAll()
        queuedRequests.removeAll()
        ready = false
        ipcNonce = Self.makeNonce()
        let python = repo + "/.venv/bin/python"
        guard FileManager.default.isExecutableFile(atPath: python) else {
            return "No Python at \(python). Run `uv sync` in \(repo)."
        }
        let log = openPrivateLog()
        let p = Process()
        p.executableURL = URL(fileURLWithPath: python)
        p.arguments = ["-m", "flow"]
        p.currentDirectoryURL = URL(fileURLWithPath: repo)
        var env = ProcessInfo.processInfo.environment
        env["FLOW_APP"] = "1"
        env["FLOW_APP_NONCE"] = ipcNonce
        // The key helper built into this app (`keys_mac.bundled`): used while it matches
        // the repo's source, so a first launch needs no Swift toolchain.
        let keys = Bundle.main.bundlePath + "/Contents/MacOS/flow-keys"
        if FileManager.default.isExecutableFile(atPath: keys) { env["FLOW_KEYS"] = keys }
        env["PYTHONUNBUFFERED"] = "1"
        p.environment = env
        let stdin = Pipe(), stdout = Pipe()
        p.standardInput = stdin
        p.standardOutput = stdout
        p.standardError = log ?? FileHandle.nullDevice
        stdout.fileHandleForReading.readabilityHandler = { [weak self, weak p] h in
            let chunk = h.availableData
            if chunk.isEmpty { h.readabilityHandler = nil }
            DispatchQueue.main.async {
                guard let self, let p, self.process === p else {
                    if chunk.isEmpty { try? log?.close() }
                    return
                }
                self.take(chunk, log: log)
            }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self, self.process === proc else { return }
                self.ready = false
                self.pendingReplies.removeAll()
                self.queuedRequests.removeAll()
                self.onExit(proc.terminationStatus)
            }
        }
        do { try p.run() } catch {
            stdout.fileHandleForReading.readabilityHandler = nil
            try? log?.close()
            return "Flow could not start: \(error.localizedDescription)"
        }
        process = p
        input = stdin.fileHandleForWriting
        return nil
    }

    private func handleLine(_ line: String, log: FileHandle?) {
        let prefix = "@flow-app "
        if line.hasPrefix(prefix) {
            let rest = String(line.dropFirst(prefix.count))
            if !ipcNonce.isEmpty {
                let auth = ipcNonce + " "
                if rest.hasPrefix(auth) {
                    onLine(String(rest.dropFirst(auth.count)))
                    return
                }
                try? log?.write(contentsOf: Data((line + "\n").utf8))
                return
            }
            onLine(rest)
        } else {
            try? log?.write(contentsOf: Data((line + "\n").utf8))
        }
    }

    private func take(_ chunk: Data, log: FileHandle?) {
        if !chunk.isEmpty {
            pending.append(chunk)
        }
        while let nl = pending.firstIndex(of: 0x0A) {
            let line = String(decoding: pending[pending.startIndex..<nl], as: UTF8.self)
            pending.removeSubrange(pending.startIndex...nl)
            handleLine(line, log: log)
        }
        if chunk.isEmpty {
            if !pending.isEmpty {
                let line = String(decoding: pending, as: UTF8.self)
                pending.removeAll()
                handleLine(line, log: log)
            }
            try? log?.close()
        }
    }

    func send(_ command: String) {
        if let onSend { onSend(command); return }
        guard let input, process?.isRunning == true else { return }
        try? input.write(contentsOf: Data((command + "\n").utf8))
    }

    func markReady() {
        ready = true
        let queued = queuedRequests
        queuedRequests.removeAll()
        for line in queued {
            send(line)
        }
    }

    func request(_ command: String) {
        let id = UUID().uuidString
        pendingReplies.insert(id)
        let line = command + "#" + id
        if onSend == nil, !ready, running {
            queuedRequests.append(line)
            return
        }
        send(line)
    }

    func takeReply(id: String) {
        pendingReplies.remove(id)
    }

    var running: Bool { process?.isRunning == true }

    func stop() {
        ready = false
        pendingReplies.removeAll()
        queuedRequests.removeAll()
        guard let p = process else {
            try? input?.close()
            input = nil
            return
        }
        if p.isRunning {
            send("quit")
        }
        try? input?.close()
        input = nil
        let deadline = Date().addingTimeInterval(3)
        while p.isRunning && Date() < deadline { usleep(50_000) }
        if p.isRunning {
            p.terminate()
            let termDeadline = Date().addingTimeInterval(0.5)
            while p.isRunning && Date() < termDeadline { usleep(50_000) }
        }
    }
}

/// The three permissions as one line for the core (`mac_app.Link.heard_access`).
func accessLine() -> String {
    func word(_ a: Access) -> String { a == .on ? "on" : a == .off ? "off" : "ask" }
    return "access \(word(micAccess())) \(word(listenAccess())) \(word(axAccess()))"
}

private final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ target: WKScriptMessageHandler) { self.target = target }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(controller, didReceive: message)
    }
}

/// Flow Home in a window of Flow.app's own (Mac parity slice 4): a Mac app's settings
/// live in the app, not in a browser tab. Only Home's own origin loads here; any other
/// link goes to the person's browser.
final class HomeWindow: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    typealias Origin = (scheme: String, host: String, port: Int?)
    private var expandedFrame: NSRect?
    private(set) var expectedOrigin: Origin?
    let window: NSWindow
    let web: WKWebView
    var onAction: (String) -> Void = { _ in }
    var recovering = false

    override init() {
        web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1120, height: 780),
                        configuration: WKWebViewConfiguration())
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1120, height: 780),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        super.init()
        window.title = "Flow"
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 760, height: 520)
        window.contentView = web
        web.navigationDelegate = self
        web.uiDelegate = self
        web.configuration.userContentController.add(WeakScriptMessageHandler(self), name: "notesSize")
        window.center()
        window.setFrameAutosaveName("FlowHome")
    }

    deinit {
        web.configuration.userContentController.removeScriptMessageHandler(forName: "notesSize")
    }

    func isNotesEditorFragment(_ fragment: String?) -> Bool {
        guard let fragment else { return false }
        if fragment == "/notes/editor" { return true }
        var components = URLComponents()
        components.query = fragment
        let items = components.queryItems ?? []
        let page = items.first(where: { $0.name == "page" })?.value
        let section = items.first(where: { $0.name == "section" })?.value
        return page == "notes" && section == "editor"
    }

    func resetOrigin() {
        expectedOrigin = nil
    }

    /// Open at `url`, or bring the open window forward: the core moves the page itself
    /// (`take_navigate`), so a window on screen keeps what it shows.
    func show(_ url: String) {
        guard let u = URL(string: url),
              let scheme = u.scheme?.lowercased(), scheme == "http",
              let host = u.host?.lowercased(), ["127.0.0.1", "localhost"].contains(host),
              let port = u.port else {
            return
        }
        if let expected = expectedOrigin {
            guard expected.scheme == scheme, expected.host == host, expected.port == port else {
                return
            }
        } else {
            expectedOrigin = (scheme: scheme, host: host, port: port)
        }
        if let current = web.url, !recovering,
           isNotesEditorFragment(current.fragment), isNotesEditorFragment(u.fragment),
           scheme == current.scheme?.lowercased(), host == current.host?.lowercased(), port == current.port {
            bringForward()
            return
        }
        if !window.isVisible || web.url == nil || recovering || web.url?.absoluteString != url {
            recovering = false
            web.load(URLRequest(url: u))
        }
        bringForward()
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.webView === web,
              isHome(message.frameInfo.request.url ?? web.url), isHome(web.url),
              let compact = message.body as? Bool else { return }
        resizeNotes(compact)
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        // A full page load skips the editor's normal unmount callback.
        resizeNotes(false)
    }

    private func resizeNotes(_ compact: Bool) {
        if compact {
            guard expandedFrame == nil, !window.styleMask.contains(.fullScreen) else { return }
            let frame = window.frame
            expandedFrame = frame
            window.setFrameAutosaveName("")
            window.minSize = NSSize(width: 480, height: 520)
            let height = min(frame.height, 680)
            window.setFrame(NSRect(x: frame.minX, y: frame.maxY - height,
                                   width: 610, height: height), display: true)
        } else if let frame = expandedFrame {
            expandedFrame = nil
            window.minSize = NSSize(width: 760, height: 520)
            window.setFrameAutosaveName("FlowHome")
            window.setFrame(window.constrainFrameRect(frame, to: window.screen), display: true)
        }
    }

    func bringForward() {
        // Stay in the Dock after the first explicit open, including after Cmd-W.
        if NSApp.activationPolicy() != .regular { NSApp.setActivationPolicy(.regular) }
        if window.isMiniaturized { window.deminiaturize(nil) }
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
    }

    func close() { window.close() }

    func coreStopped() {
        recovering = true
        web.evaluateJavaScript("window.flowCoreStopped && window.flowCoreStopped()") { _, _ in }
    }

    func isHome(_ url: URL?) -> Bool {
        Self.isHome(url, expected: expectedOrigin)
    }

    static func isHome(_ url: URL?, expected: Origin? = nil) -> Bool {
        guard let url, let scheme = url.scheme?.lowercased() else { return false }
        if scheme == "about" { return url.absoluteString == "about:blank" }
        guard let host = url.host?.lowercased(), ["127.0.0.1", "localhost"].contains(host),
              let expected else { return false }
        return scheme == expected.scheme && host == expected.host && url.port == expected.port
    }

    static func isExternalWebURL(_ url: URL?) -> Bool {
        guard let scheme = url?.scheme?.lowercased() else { return false }
        return scheme == "http" || scheme == "https"
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.request.url?.scheme?.lowercased() == "flow-action" {
            if action.targetFrame?.isMainFrame == true, isHome(webView.url) {
                onAction(action.request.url?.host ?? "")
            }
            decisionHandler(.cancel)
            return
        }
        if isHome(action.request.url) { decisionHandler(.allow); return }
        if let url = action.request.url, Self.isExternalWebURL(url) { NSWorkspace.shared.open(url) }
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url, Self.isExternalWebURL(url) { NSWorkspace.shared.open(url) }
        return nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }
}

/// The keys a text field expects (Cmd-C, Cmd-V, Cmd-A, Cmd-Z, Cmd-W): an accessory app
/// shows no menu bar, but its main menu still carries the key equivalents.
func editMenu() -> NSMenu {
    let main = NSMenu()
    let appItem = NSMenuItem()
    let appMenu = NSMenu()
    appMenu.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
    appMenu.addItem(.separator())
    appMenu.addItem(withTitle: "Quit Flow", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    appItem.submenu = appMenu
    main.addItem(appItem)
    let editItem = NSMenuItem()
    editItem.title = "Edit"
    let edit = NSMenu(title: "Edit")
    edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
    let redo = edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "z")
    redo.keyEquivalentModifierMask = [.command, .shift]
    edit.addItem(.separator())
    edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
    edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
    edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
    edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
    editItem.submenu = edit
    main.addItem(editItem)
    return main
}

func healthWord(_ state: String) -> String {
    switch state {
    case "listening": return "Listening"
    case "working": return "Working"
    case "needs_you": return "Needs you"
    case "stopped": return "Stopped"
    default: return "Ready"
    }
}

func healthIcon(_ state: String) -> NSImage {
    let image = NSImage(size: NSSize(width: 16, height: 16))
    image.lockFocus()
    NSColor.black.setStroke()
    NSColor.black.setFill()
    func point(_ x: CGFloat, _ y: CGFloat) -> NSPoint { NSPoint(x: x, y: 16 - y) }
    func stroke(_ path: NSBezierPath) {
        path.lineWidth = 1.4
        path.lineCapStyle = .round
        path.lineJoinStyle = .round
        path.stroke()
    }
    func line(_ x1: CGFloat, _ y1: CGFloat, _ x2: CGFloat, _ y2: CGFloat) {
        let path = NSBezierPath()
        path.move(to: point(x1, y1))
        path.line(to: point(x2, y2))
        stroke(path)
    }
    switch state {
    case "listening":
        stroke(NSBezierPath(roundedRect: NSRect(x: 5.6, y: 6.0, width: 4.8, height: 8.4),
                            xRadius: 2.4, yRadius: 2.4))
        let bowl = NSBezierPath()
        bowl.appendArc(withCenter: point(8, 7.6), radius: 4.8,
                       startAngle: 180, endAngle: 360, clockwise: false)
        stroke(bowl)
        line(8, 12.4, 8, 14.6)
    case "working":
        let arc = NSBezierPath()
        arc.appendArc(withCenter: point(8, 8), radius: 5.6,
                      startAngle: 90, endAngle: 180, clockwise: true)
        stroke(arc)
    case "needs_you":
        let triangle = NSBezierPath()
        triangle.move(to: point(8, 2.6))
        triangle.line(to: point(14, 13))
        triangle.line(to: point(2, 13))
        triangle.close()
        stroke(triangle)
        line(8, 6.6, 8, 9.6)
        NSBezierPath(ovalIn: NSRect(x: 7.3, y: 3.9, width: 1.4, height: 1.4)).fill()
    case "stopped":
        stroke(NSBezierPath(ovalIn: NSRect(x: 2.2, y: 2.2, width: 11.6, height: 11.6)))
        line(5.6, 8, 10.4, 8)
    default:
        for (x, top, bottom) in [(2.6, 6.6, 9.4), (5.3, 4.6, 11.4), (8.0, 2.8, 13.2),
                                 (10.7, 4.6, 11.4), (13.4, 6.6, 9.4)] {
            line(x, top, x, bottom)
        }
    }
    image.unlockFocus()
    image.isTemplate = true
    image.accessibilityDescription = "Flow: \(healthWord(state))"
    return image
}

protocol NotificationCentering: AnyObject {
    func add(_ request: UNNotificationRequest)
    func removeDeliveredNotifications(withIdentifiers identifiers: [String])
    func removePendingNotificationRequests(withIdentifiers identifiers: [String])
    func setNotificationCategories(_ categories: Set<UNNotificationCategory>)
}

final class SystemNotifications: NotificationCentering {
    let center = UNUserNotificationCenter.current()
    func add(_ request: UNNotificationRequest) { center.add(request) }
    func removeDeliveredNotifications(withIdentifiers identifiers: [String]) {
        center.removeDeliveredNotifications(withIdentifiers: identifiers)
    }
    func removePendingNotificationRequests(withIdentifiers identifiers: [String]) {
        center.removePendingNotificationRequests(withIdentifiers: identifiers)
    }
    func setNotificationCategories(_ categories: Set<UNNotificationCategory>) {
        center.setNotificationCategories(categories)
    }
}

final class App: NSObject, NSApplicationDelegate, NSMenuDelegate, UNUserNotificationCenterDelegate {
    let core = Core()
    var item: NSStatusItem?
    var mode = "dictate"
    var canPasteLast = false
    var lastText = ""
    var menuStatus = ""
    var holdsDraft = false
    var fnTalks = false
    var pillShown = false
    var pinned = ""
    var target = ""
    var state = "idle"
    var health = "ready"
    var activeFailures: Set<String> = []
    var notifiedFailures: Set<String> = []
    var deliveredFailures: Set<String> = []
    var notificationCategories: [String: UNNotificationCategory] = [:]
    var failureRecords: [String: (sentence: String, label: String, action: String)] = [:]
    var failureContexts: [String: String] = [:]
    var quitting = false
    var stopped: String?
    var coreStartedAt: TimeInterval = ProcessInfo.processInfo.systemUptime
    var crashDates: [TimeInterval] = []
    lazy var home = HomeWindow()
    var saidAccess = ""
    var accessTimer: Timer?
    private var accessTimerInterval: TimeInterval = 0
    var notePermissions: () -> Void = noteGranted
    lazy var notifications: NotificationCentering = SystemNotifications()
    var openURL: (String) -> Void = open
    var microphoneAccess: () -> Access = micAccess
    var inputMonitoringAccess: () -> Access = listenAccess
    var accessibilityAccess: () -> Access = axAccess

    func applicationDidFinishLaunching(_ note: Notification) {
        signal(SIGPIPE, SIG_IGN)
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        showHealth("ready")
        UNUserNotificationCenter.current().delegate = self
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert]) { _, _ in }
        home.onAction = { [weak self] action in
            if action == "restart" { self?.startAgain() }
            if action == "report" { self?.reportCrash() }
        }
        let menu = NSMenu()
        menu.delegate = self
        menu.autoenablesItems = false
        item?.menu = menu
        core.onLine = { [weak self] line in self?.heard(line) }
        core.onExit = { [weak self] status in self?.coreEnded(status) }
        NSApp.mainMenu = editMenu()
        // The permissions as they change, for Home's first run: a switch flipped in
        // System Settings shows there without a reload. Slow down once all three are on.
        updateAccessTimer()
        clearStaleGrants()
        if needsAsking() && !UserDefaults.standard.bool(forKey: "asked") {
            setUp { [weak self] in self?.startCore() }
        } else {
            startCore()
        }
    }

    func updateAccessTimer() {
        let allOn = microphoneAccess() == .on && inputMonitoringAccess() == .on && accessibilityAccess() == .on
        let want: TimeInterval = allOn ? 15.0 : 1.5
        guard accessTimer == nil || accessTimerInterval != want else { return }
        accessTimer?.invalidate()
        accessTimerInterval = want
        accessTimer = Timer.scheduledTimer(withTimeInterval: want, repeats: true) { [weak self] _ in
            self?.tellAccess()
        }
    }

    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if home.window.isVisible || home.window.isMiniaturized {
            home.bringForward()
        } else {
            core.request("open-home")
        }
        return false
    }

    func applicationWillTerminate(_ note: Notification) {
        accessTimer?.invalidate()
        accessTimer = nil
        quitting = true
        core.stop()
    }

    // MARK: the core

    func startCore() {
        stopped = nil
        home.resetOrigin()
        guard let repo = repoPath() else {
            stopped = "Flow does not know where its folder is. Run scripts/build_mac_app.py again."
            return
        }
        if let why = core.start(repo: repo) {
            stopped = why
            showHealth("stopped")
        } else {
            coreStartedAt = ProcessInfo.processInfo.systemUptime
            showHealth("ready")
        }
        saidAccess = ""
        tellAccess()
    }

    func tellAccess() {
        updateAccessTimer()
        guard core.running else { return }
        let line = accessLine()
        if line != saidAccess {
            saidAccess = line
            notePermissions()
            core.send(line)
        }
    }

    func heard(_ line: String) {
        let words = line.split(separator: " ").map(String.init)
        switch words.first {
        case "ready": core.markReady()
        case "mode": if words.count > 1 { mode = words[1] }
        case "last": canPasteLast = words.count > 1 && words[1] == "1"
        case "last-text":
            let value = String(line.dropFirst("last-text".count)).trimmingCharacters(in: .whitespaces)
            lastText = value.isEmpty ? "" : decoded(value)
        case "status":
            let value = String(line.dropFirst("status".count)).trimmingCharacters(in: .whitespaces)
            menuStatus = value.isEmpty ? "" : decoded(value)
        case "draft": holdsDraft = words.count > 1 && words[1] == "1"
        case "fn": fnTalks = words.count > 1 && words[1] == "1"
        case "pill": pillShown = words.count > 1 && words[1] == "1"
        case "state": if words.count > 1 { state = words[1] }
        case "health":
            if words.count > 1 { showHealth(words[1]) }
            syncNotifications()
        case "failure-info":
            if words.count > 4,
               let sentenceData = Data(base64Encoded: words[2]),
               let labelData = Data(base64Encoded: words[3]),
               let sentence = String(data: sentenceData, encoding: .utf8),
               let label = String(data: labelData, encoding: .utf8) {
                failureRecords[words[1]] = (sentence, label, words[4])
            }
        case "failure":
            if words.count > 1 { activeFailures.insert(words[1]) }
            syncNotifications()
        case "fixed":
            if words.count > 1 {
                let code = words[1]
                let wasNotified = notifiedFailures.contains(code)
                activeFailures.remove(code)
                if wasNotified {
                    withdraw(code)
                    notifyFixed(code)
                }
            }
        case "ok": if words.count > 1 { core.takeReply(id: words[1]) }
        case "fail":
            if words.count > 2 {
                core.takeReply(id: words[1])
                _ = alert("Flow could not finish that menu action", words[2], ["OK"])
            }
        case "pin":
            let rest = String(line.dropFirst("pin".count)).trimmingCharacters(in: .whitespaces)
            pinned = rest == "-" ? "" : rest
            showHealth(health)
        case "target":
            let rest = String(line.dropFirst("target".count)).trimmingCharacters(in: .whitespaces)
            target = rest == "-" ? "" : rest
        case "home": if words.count > 1 { home.show(words[1]) }
        case "home-close": home.close()
        case "ask":
            switch words.count > 1 ? words[1] : "" {
            case "mic": askMic { [weak self] in self?.tellAccess() }
            case "listen": askListen(); tellAccess()
            case "ax": askAX(); tellAccess()
            default: break
            }
        case "relaunch": relaunch()
        default: break
        }
    }

    func showHealth(_ next: String) {
        health = next
        item?.button?.image = healthIcon(next)
        item?.button?.title = ""
        item?.button?.toolTip = "Flow: \(healthWord(next))"
    }

    func permissionCause() -> String {
        if microphoneAccess() == .off { return "mic" }
        if inputMonitoringAccess() == .off { return "listen" }
        return "ax"
    }

    func failureInfo(_ code: String) -> (sentence: String, label: String, action: String) {
        if code == "permission_off" {
            return switch permissionCause() {
            case "mic": ("Microphone is off. Turn it on to dictate.",
                         "Open Microphone", "open_permissions")
            case "listen": ("Input Monitoring is off. Clicking the pill still works.",
                            "Open Input Monitoring", "open_permissions")
            default: ("Accessibility is off. Flow cannot paste your words.",
                      "Open Accessibility", "open_permissions")
            }
        }
        return failureRecords[code] ?? ("Flow needs you. Open Flow for the next step.",
                                       "Open Flow", "open-home")
    }

    func syncNotifications() {
        let standing: Set<String> = ["permission_off", "key_helper_exited", "mic_gone",
                                     "model_missing", "core_crashed"]
        let current = activeFailures.filter {
            standing.contains($0) && ($0 == "core_crashed" || (health == "needs_you" && !pillShown))
        }
        for code in notifiedFailures.subtracting(current) { suppress(code) }
        for code in current.subtracting(notifiedFailures) { notify(code) }
    }

    func notify(_ code: String) {
        if code == "permission_off" { failureContexts[code] = permissionCause() }
        let info = failureInfo(code)
        let content = UNMutableNotificationContent()
        content.title = code == "core_crashed" ? "Flow: Stopped" : "Flow: Needs you"
        content.body = code == "permission_off" && failureContexts[code] == "listen"
            ? "Input Monitoring is off. Turn it on to use your shortcut." : info.sentence
        content.userInfo = ["code": code, "action": info.action]
        content.categoryIdentifier = "flow-" + code
        let action = UNNotificationAction(identifier: info.action, title: info.label)
        let category = UNNotificationCategory(identifier: "flow-" + code, actions: [action],
                                              intentIdentifiers: [])
        notificationCategories[category.identifier] = category
        notifications.setNotificationCategories(Set(notificationCategories.values))
        let request = UNNotificationRequest(identifier: "flow-" + code, content: content, trigger: nil)
        notifications.add(request)
        notifiedFailures.insert(code)
        deliveredFailures.insert(code)
    }

    func notifyFixed(_ code: String) {
        let content = UNMutableNotificationContent()
        let context = failureContexts.removeValue(forKey: code)
        (content.title, content.body) = switch (code, context) {
        case ("permission_off", "mic"): ("Your microphone works again", "Microphone is on.")
        case ("permission_off", "listen"): ("Your shortcut works again", "Input Monitoring is on.")
        case ("permission_off", _): ("Flow can paste again", "Accessibility is on.")
        case ("core_crashed", _): ("Dictation works again", "Flow is ready.")
        default: ("Flow works again", "The problem is fixed.")
        }
        let request = UNNotificationRequest(identifier: "flow-fixed-" + code,
                                            content: content, trigger: nil)
        notifications.add(request)
    }

    func suppress(_ code: String) {
        guard deliveredFailures.remove(code) != nil else { return }
        let id = "flow-" + code
        notifications.removeDeliveredNotifications(withIdentifiers: [id])
        notifications.removePendingNotificationRequests(withIdentifiers: [id])
    }

    func withdraw(_ code: String) {
        suppress(code)
        notifiedFailures.remove(code)
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                didReceive response: UNNotificationResponse) async {
        let action = response.notification.request.content.userInfo["action"] as? String ?? ""
        await MainActor.run {
            self.runFailureAction(action)
        }
    }

    func runFailureAction(_ action: String) {
        switch action {
        case "open_permissions":
            if microphoneAccess() == .off { openURL(micPane) }
            else if inputMonitoringAccess() == .off { openURL(listenPane) }
            else { openURL(axPane) }
        case "choose_microphone": openURL(micPane)
        case "download_model": core.request("open-home models")
        case "restart_dictation": startAgain()
        case "open-home": core.request("open-home")
        default: break
        }
    }

    func coreEnded(_ status: Int32) {
        state = "idle"
        if quitting { return }
        if status == 0 {
            // Quit Flow from the pill's own menu: the whole app goes, as on Windows.
            NSApp.terminate(nil)
            return
        }
        let ended = ProcessInfo.processInfo.systemUptime
        crashDates = crashDates.filter { ended - $0 <= CrashPolicy.windowSeconds }
        crashDates.append(ended)
        let runtime = ended - coreStartedAt
        if CrashPolicy.mayRestart(runtime: runtime, crashCount: crashDates.count) {
            startCore()
            return
        }
        stopped = "Dictation has stopped (exit \(status)). Restart it before your next hold."
        showHealth("stopped")
        activeFailures.insert("core_crashed")
        syncNotifications()
        home.coreStopped()
    }

    // MARK: permissions

    func needsAsking() -> Bool {
        micAccess() != .on || listenAccess() != .on || axAccess() != .on
    }

    /// The three questions, one at a time, while someone is watching: before the core
    /// starts, so the microphone dialog is this one and not one the core's first open
    /// would raise. Each Flow alert says what the next macOS dialog is for.
    func setUp(then done: @escaping () -> Void) {
        UserDefaults.standard.set(true, forKey: "asked")
        NSApp.activate(ignoringOtherApps: true)
        let start = alert("Set up Flow on this Mac",
                          "macOS will ask you about three things, each naming Flow:\n\n"
                          + "• Microphone, so Flow can hear you.\n"
                          + "• Input Monitoring, so holding Control+Command talks.\n"
                          + "• Accessibility, so your words are pasted where you were.",
                          ["Continue", "Later"])
        guard start == .alertFirstButtonReturn else { done(); return }
        let before = (listenAccess(), axAccess())
        askMic { [weak self] in
            guard let self else { return }
            self.askListen()
            self.askAX()
            let after = (listenAccess(), axAccess())
            let askedTCC = before.0 == .off || before.1 == .off
            if after != before || (askedTCC && (after.0 == .off || after.1 == .off)) {
                let r = self.alert("Relaunch Flow",
                                   "Input Monitoring and Accessibility take effect when Flow starts again.",
                                   ["Relaunch Flow", "Later"])
                if r == .alertFirstButtonReturn { self.relaunch(); return }
            }
            done()
        }
    }

    func askMic(then next: @escaping () -> Void) {
        switch micAccess() {
        case .notAsked:
            AVCaptureDevice.requestAccess(for: .audio) { _ in DispatchQueue.main.async(execute: next) }
        case .off:
            if alert("Microphone is off for Flow",
                     "Switch Flow on in Privacy & Security > Microphone.",
                     ["Open Microphone settings", "Skip"]) == .alertFirstButtonReturn {
                open(micPane)
                _ = alert("Microphone", "When Flow is switched on, come back here.", ["Done"])
            }
            next()
        case .on:
            next()
        }
    }

    func askListen() {
        guard listenAccess() != .on else { return }
        _ = CGRequestListenEventAccess()
        _ = alert("Input Monitoring",
                  "In the window macOS opened, choose Open System Settings and switch Flow on "
                  + "under Input Monitoring. Then come back here.",
                  ["Done"])
    }

    func askAX() {
        guard axAccess() != .on else { return }
        let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
        _ = AXIsProcessTrustedWithOptions(options)
        _ = alert("Accessibility",
                  "In the window macOS opened, choose Open System Settings and switch Flow on "
                  + "under Accessibility. Then come back here.",
                  ["Done"])
    }

    @discardableResult
    func alert(_ title: String, _ text: String, _ buttons: [String]) -> NSApplication.ModalResponse {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = title
        a.informativeText = text
        for b in buttons { a.addButton(withTitle: b) }
        return a.runModal()
    }

    func relaunch() {
        quitting = true
        accessTimer?.invalidate()
        accessTimer = nil
        core.stop()
        let path = Bundle.main.bundlePath
        let pid = String(ProcessInfo.processInfo.processIdentifier)
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = [
            "-c",
            "i=0; while kill -0 \"$1\" 2>/dev/null && [ $i -lt 50 ]; do sleep 0.1; i=$((i+1)); done; /usr/bin/open \"$2\"",
            "flow-relaunch", pid, path,
        ]
        try? p.run()
        NSApp.terminate(nil)
    }

    // MARK: the menu

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        notePermissions()
        let running = core.running
        if let stopped {
            add(menu, "Dictation has stopped", nil).isEnabled = false
            add(menu, stopped, nil).isEnabled = false
            add(menu, "Restart dictation", #selector(startAgain))
            add(menu, "Report the crash…", #selector(reportCrash))
            menu.addItem(.separator())
            add(menu, "Open Flow", #selector(openHome)).isEnabled = running
            addSettingsAndQuit(menu)
            return
        }
        if health == "needs_you", let code = activeFailures.sorted().first {
            let info = failureInfo(code)
            add(menu, info.sentence, nil).isEnabled = false
            let label = info.label + (code == "permission_off" ? "…" : "")
            let fix = add(menu, label, #selector(failureFix(_:)))
            fix.representedObject = info.action
            if code == "permission_off" {
                add(menu, "Help: Flow isn’t in the list…", #selector(permissionHelp))
            }
            menu.addItem(.separator())
            add(menu, "Open Flow", #selector(openHome)).isEnabled = running
            let paste = add(menu, pasteTitle(), #selector(pasteLast))
            paste.isEnabled = running && canPasteLast
            add(menu, pillShown ? "Hide the pill" : "Show the pill",
                #selector(togglePill)).isEnabled = running
            addSettingsAndQuit(menu)
            return
        }
        add(menu, healthWord(health), nil).isEnabled = false
        if !menuStatus.isEmpty { add(menu, menuStatus, nil).isEnabled = false }
        menu.addItem(.separator())
        add(menu, "Open Flow", #selector(openHome)).isEnabled = running
        let notes = add(menu, "Open notes", #selector(openNotes))
        notes.isEnabled = running
        notes.keyEquivalent = "s"
        notes.keyEquivalentModifierMask = [.option, .shift]
        let paste = add(menu, pasteTitle(), #selector(pasteLast))
        paste.isEnabled = running && canPasteLast
        paste.keyEquivalent = "z"
        paste.keyEquivalentModifierMask = [.option, .shift]
        menu.addItem(.separator())
        let pill = add(menu, pillShown ? "Hide the pill" : "Show the pill", #selector(togglePill))
        pill.isEnabled = running
        pill.state = pillShown ? .on : .off
        let draft = add(menu, "Hold a draft for \(target.isEmpty ? "this window" : target)",
                        #selector(toggleDraft))
        draft.isEnabled = running && !target.isEmpty
        draft.state = holdsDraft ? .on : .off
        let pin = add(menu, pinned.isEmpty ? "Pin to \(target.isEmpty ? "this window" : target)"
                                           : "Unpin \(pinned)", #selector(togglePin))
        pin.isEnabled = running && (pinned.isEmpty ? !target.isEmpty : true)
        pin.state = pinned.isEmpty ? .off : .on
        let microphone = add(menu, "Microphone", nil)
        microphone.isEnabled = running
        let microphones = NSMenu()
        microphones.autoenablesItems = false
        let firstPart = menuStatus.components(separatedBy: " · ").first ?? ""
        let current = firstPart.isEmpty ? "Microphone" : firstPart
        add(microphones, current, nil).isEnabled = false
        add(microphones, "Change microphone…", #selector(changeMicrophone)).isEnabled = running
        microphone.submenu = microphones
        add(menu, "Hide the pill for an hour", #selector(hideForHour)).isEnabled = running
        addSettingsAndQuit(menu)
    }

    func pasteTitle() -> String {
        guard canPasteLast else { return "Paste last" }
        let oneLine = lastText.components(separatedBy: .newlines).joined(separator: " ")
        let excerpt = oneLine.count > 26 ? String(oneLine.prefix(26)) + "…" : oneLine
        return "Paste last: “\(excerpt)”"
    }

    func addSettingsAndQuit(_ menu: NSMenu) {
        menu.addItem(.separator())
        let settings = add(menu, "Settings…", #selector(openSettings))
        settings.keyEquivalent = ","
        settings.keyEquivalentModifierMask = [.command]
        let quit = add(menu, "Quit Flow", #selector(quit))
        quit.keyEquivalent = "q"
        quit.keyEquivalentModifierMask = [.command]
    }

    @discardableResult
    func add(_ menu: NSMenu, _ title: String, _ action: Selector?) -> NSMenuItem {
        let i = NSMenuItem(title: title, action: action, keyEquivalent: "")
        i.target = self
        menu.addItem(i)
        return i
    }

    @objc func openHome() { core.request("open-home") }
    @objc func openNotes() { core.request("open-notes") }
    @objc func changeMicrophone() { core.request("open-home settings/microphone") }
    @objc func openSettings() { core.request("open-home settings") }
    @objc func pasteLast() { core.request("paste-last") }
    @objc func togglePill() { core.request(pillShown ? "hide-pill" : "show-pill") }
    @objc func toggleDraft() { core.request("toggle-draft") }
    @objc func togglePin() { core.request("pin") }
    @objc func hideForHour() { core.request("hide-hour") }
    @objc func pickMode(_ sender: NSMenuItem) {
        if let key = sender.representedObject as? String { core.request("mode " + key) }
    }
    @objc func failureFix(_ sender: NSMenuItem) {
        if let action = sender.representedObject as? String { runFailureAction(action) }
    }
    @objc func openPane(_ sender: NSMenuItem) {
        if let url = sender.representedObject as? String { open(url) }
    }
    @objc func permissionHelp() {
        if alert("Flow isn’t in Input Monitoring",
                 "Open Input Monitoring, click +, and choose Flow from Applications. "
                 + "If Flow is already listed, switch it off and on again.",
                 ["Open Input Monitoring", "Cancel"]) == .alertFirstButtonReturn {
            open(listenPane)
        }
    }
    @objc func setUpAgain() {
        UserDefaults.standard.set(false, forKey: "asked")
        setUp { }
    }
    @objc func relaunchNow() { relaunch() }
    @objc func startAgain() {
        crashDates = []
        activeFailures.remove("core_crashed")
        withdraw("core_crashed")
        startCore()
        core.request("open-home")
    }
    @objc func reportCrash() {
        if let url = URL(string: "https://github.com/samartomar/flow/issues/new") {
            NSWorkspace.shared.open(url)
        }
    }
    @objc func openLog() { NSWorkspace.shared.open(URL(fileURLWithPath: logPath)) }
    @objc func quit() { NSApp.terminate(nil) }
}

// Single-source copy of native/crash_policy.swift (generated by flow.supervisor.render_swift); update via flow/supervisor.py.
// GENERATED by flow.supervisor.render_swift: one crash policy on both OSes.
import Foundation

enum CrashPolicy {
    static let minRuntimeSeconds: TimeInterval = 30.0
    static let windowSeconds: TimeInterval = 600.0

    static func mayRestart(runtime: TimeInterval, crashCount: Int) -> Bool {
        runtime >= minRuntimeSeconds && crashCount == 1
    }
}

#if !FLOW_APP_TESTS
signal(SIGPIPE, SIG_IGN)
let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
#endif
