import AppKit
import UserNotifications

var failures: [String] = []

func expect(_ condition: @autoclosure () -> Bool, _ message: String) {
    if !condition() { failures.append(message) }
}

func testHealthIcons() {
    let states = ["ready", "listening", "working", "needs_you", "stopped"]
    var drawings: Set<Data> = []
    for state in states {
        let image = healthIcon(state)
        expect(image.isTemplate, "\(state) is not a template image")
        expect(image.size == NSSize(width: 16, height: 16), "\(state) has the wrong size")
        expect(image.accessibilityDescription == "Flow: \(healthWord(state))",
               "\(state) has the wrong accessibility label")
        if let data = image.tiffRepresentation { drawings.insert(data) }
    }
    expect(drawings.count == states.count, "health states do not have five distinct drawings")
}

func menuTitles(_ menu: NSMenu) -> [String] {
    menu.items.filter { !$0.isSeparatorItem }.map(\.title)
}

func actionTitles(_ menu: NSMenu) -> [String] {
    menu.items.filter { $0.action != nil && $0.isEnabled }.map(\.title)
}

func encoded(_ text: String) -> String {
    Data(text.utf8).base64EncodedString()
}

func testReadyMenu() {
    let app = App()
    app.notePermissions = {}
    app.heard("status \(encoded("MacBook Pro Microphone · Claude Code"))")
    app.heard("last-text \(encoded("Look at why the export job stopped"))")
    app.heard("draft 1")
    app.canPasteLast = true
    app.target = "Terminal"
    let menu = NSMenu()
    menu.autoenablesItems = false
    app.menuNeedsUpdate(menu)
    expect(menuTitles(menu) == [
        "Ready", "MacBook Pro Microphone · Claude Code", "Open Flow", "Open notes",
        "Paste last: “Look at why the export job…”", "Show the pill",
        "Hold a draft for Terminal", "Pin to Terminal", "Microphone",
        "Hide the pill for an hour", "Settings…", "Quit Flow",
    ], "Ready menu rows differ: \(menuTitles(menu))")
    expect(menu.item(withTitle: "Hold a draft for Terminal")?.state == .on,
           "draft preference is not checked")
    expect(menu.item(withTitle: "Microphone")?.submenu != nil,
           "Microphone is not a submenu")
}

func testNeedsYouAndStoppedMenus() {
    let app = App()
    app.notePermissions = {}
    app.health = "needs_you"
    app.activeFailures = ["permission_off"]
    app.microphoneAccess = { .on }
    app.inputMonitoringAccess = { .off }
    app.accessibilityAccess = { .on }
    app.failureRecords["permission_off"] = (
        "A macOS permission is off. Your next hold cannot finish.",
        "Open privacy settings", "open_permissions")
    let needs = NSMenu()
    needs.autoenablesItems = false
    app.menuNeedsUpdate(needs)
    expect(Array(actionTitles(needs).prefix(2)) == [
        "Open Input Monitoring…", "Help: Flow isn’t in the list…",
    ], "Needs-you fix/help are not the first actions: \(actionTitles(needs))")
    expect(menuTitles(needs).contains("Settings…"), "Needs-you menu has no Settings")
    expect(!menuTitles(needs).contains("Type"), "Needs-you menu retains legacy mode rows")

    app.health = "stopped"
    app.stopped = "It quit at 16:58."
    app.activeFailures = []
    let stopped = NSMenu()
    stopped.autoenablesItems = false
    app.menuNeedsUpdate(stopped)
    expect(Array(actionTitles(stopped).prefix(2)) == ["Restart dictation", "Report the crash…"],
           "Stopped recovery actions differ: \(actionTitles(stopped))")
    expect(menuTitles(stopped).contains("Settings…"), "Stopped menu has no Settings")
}

func testMenuCommandsHaveRequestIDs() {
    let app = App()
    var sent: [String] = []
    app.core.onSend = { sent.append($0) }
    app.openHome()
    app.openNotes()
    app.pasteLast()
    app.togglePill()
    app.toggleDraft()
    app.togglePin()
    app.hideForHour()
    app.openSettings()
    let commands = sent.map { $0.split(separator: "#", maxSplits: 1).first.map(String.init) ?? "" }
    expect(commands == ["open-home", "open-notes", "paste-last", "show-pill",
                        "toggle-draft", "pin", "hide-hour", "open-home settings"],
           "menu commands differ: \(commands)")
    expect(sent.allSatisfy { $0.contains("#") && !$0.hasSuffix("#") },
           "a menu command has no request ID")
}

final class FakeNotifications: NotificationCentering {
    var added: [UNNotificationRequest] = []
    var delivered: [String] = []
    var pending: [String] = []
    var categories: Set<UNNotificationCategory> = []

    func add(_ request: UNNotificationRequest) { added.append(request) }
    func removeDeliveredNotifications(withIdentifiers identifiers: [String]) {
        delivered.append(contentsOf: identifiers)
    }
    func removePendingNotificationRequests(withIdentifiers identifiers: [String]) {
        pending.append(contentsOf: identifiers)
    }
    func setNotificationCategories(_ categories: Set<UNNotificationCategory>) {
        self.categories = categories
    }
}

func testNotificationsAndPermissionFix() {
    let app = App()
    let center = FakeNotifications()
    app.notifications = center
    app.health = "needs_you"
    app.pillShown = false
    app.activeFailures = ["permission_off"]
    app.microphoneAccess = { .on }
    app.inputMonitoringAccess = { .off }
    app.accessibilityAccess = { .on }
    app.failureRecords["permission_off"] = (
        "A macOS permission is off. Your next hold cannot finish.",
        "Open privacy settings", "open_permissions")
    app.syncNotifications()
    app.syncNotifications()
    expect(center.added.count == 1, "one cause delivered more than one notification")
    let first = center.added.first
    expect(first?.identifier == "flow-permission_off", "wrong cause notification ID")
    expect(first?.content.body == "Input Monitoring is off. Turn it on to use your shortcut.",
           "notification has the wrong cause body")
    expect(first?.content.userInfo["action"] as? String == "open_permissions",
           "notification lost its fix action")
    expect(center.categories.first?.actions.first?.title == "Open Input Monitoring",
           "notification has the wrong fix label")

    var opened: [String] = []
    app.openURL = { opened.append($0) }
    app.microphoneAccess = { .on }
    app.inputMonitoringAccess = { .off }
    app.accessibilityAccess = { .on }
    app.runFailureAction("open_permissions")
    expect(opened == [listenPane], "permission fix opened the wrong pane: \(opened)")

    app.lastText = "private dictated words"
    app.heard("health ready")
    app.heard("fixed permission_off")
    app.heard("fixed permission_off")
    expect(center.delivered == ["flow-permission_off"], "cause was not withdrawn once")
    expect(center.pending == ["flow-permission_off"], "pending cause was not withdrawn once")
    expect(center.added.count == 2, "fixed notice was not delivered exactly once")
    let fixed = center.added.last
    expect(fixed?.identifier == "flow-fixed-permission_off", "wrong fixed notification ID")
    expect(fixed?.content.title == "Your shortcut works again", "wrong fixed title")
    expect(fixed?.content.body == "Input Monitoring is on.", "wrong fixed body")
    expect(fixed?.content.body.contains("private dictated words") == false,
           "notification contains dictated text")
}

func testOpenFlowAppearsInDock() {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let home = HomeWindow()
    home.show("about:blank")
    expect(app.activationPolicy() == .regular, "Open Flow should show the Dock icon")
    expect(home.window.isVisible, "Home should be visible")
    home.close()
    expect(app.activationPolicy() == .regular, "Closing Home must keep the Dock shortcut")
}

func testCrashPolicy() {
    expect(!CrashPolicy.mayRestart(runtime: 29.9, crashCount: 1),
           "CrashPolicy should not restart before minRuntimeSeconds")
    expect(CrashPolicy.mayRestart(runtime: 30.0, crashCount: 1),
           "CrashPolicy should restart at minRuntimeSeconds on first crash")
    expect(!CrashPolicy.mayRestart(runtime: 120.0, crashCount: 2),
           "CrashPolicy should not restart on second crash in window")
}

func testHomeOriginIsolation() {
    let expected: HomeWindow.Origin = ("http", "127.0.0.1", 51234)
    expect(HomeWindow.isHome(URL(string: "http://127.0.0.1:51234/"), expected: expected),
           "exact Home origin should be allowed")
    expect(HomeWindow.isHome(URL(string: "http://127.0.0.1:51234/?w=1#token=t"), expected: expected),
           "exact Home origin with query/fragment should be allowed")
    expect(!HomeWindow.isHome(URL(string: "http://127.0.0.1:9999/"), expected: expected),
           "different port on 127.0.0.1 must not be treated as Home")
    expect(!HomeWindow.isHome(URL(string: "http://localhost:51234/"), expected: expected),
           "different host localhost vs 127.0.0.1 must not be treated as Home")
    expect(!HomeWindow.isHome(URL(string: "https://127.0.0.1:51234/"), expected: expected),
           "different scheme must not be treated as Home")
    expect(!HomeWindow.isHome(URL(string: "file:///etc/passwd"), expected: expected),
           "file URL must not be treated as Home")
    expect(HomeWindow.isHome(URL(string: "about:blank"), expected: expected),
           "about:blank should be allowed")
    expect(!HomeWindow.isHome(URL(string: "about:srcdoc"), expected: expected),
           "other about URLs must not be treated as Home")
    expect(HomeWindow.isExternalWebURL(URL(string: "https://example.com")),
           "https URL should be allowed externally")
    expect(HomeWindow.isExternalWebURL(URL(string: "http://example.com")),
           "http URL should be allowed externally")
    expect(!HomeWindow.isExternalWebURL(URL(string: "file:///etc/passwd")),
           "file URL must not open via NSWorkspace")
    expect(!HomeWindow.isExternalWebURL(URL(string: "javascript:alert(1)")),
           "javascript URL must not open via NSWorkspace")

    let home = HomeWindow()
    expect(!home.isHome(URL(string: "http://127.0.0.1:8080/")),
           "instance must reject localhost before show sets expected origin")
    home.show("http://127.0.0.1:54321/?w=1#token=t")
    expect(home.isHome(URL(string: "http://127.0.0.1:54321/settings")),
           "instance must allow exact shown origin")
    expect(!home.isHome(URL(string: "http://127.0.0.1:8080/")),
           "instance must reject different port after show")
    expect(home.isNotesEditorFragment("/notes/editor"),
           "canonical notes editor fragment should match")
    expect(home.isNotesEditorFragment("code=abc&page=notes&section=editor"),
           "bootstrap code notes editor fragment should match")
    expect(!home.isNotesEditorFragment("code=abc&page=notes"),
           "notes index fragment should not match notes editor")
    home.close()
}

func testMenuEmptyStatusFallsBackToMicrophone() {
    let app = App()
    app.notePermissions = {}
    app.menuStatus = ""
    let menu = NSMenu()
    menu.autoenablesItems = false
    app.menuNeedsUpdate(menu)
    let sub = menu.item(withTitle: "Microphone")?.submenu
    expect(sub?.items.first?.title == "Microphone",
           "empty menuStatus should fall back to Microphone, got \(sub?.items.first?.title ?? "nil")")
}

func testCoreReadyState() {
    let core = Core()
    expect(!core.ready, "Core should not start ready")
    core.markReady()
    expect(core.ready, "markReady should set ready")
    core.stop()
    expect(!core.ready, "stop should clear ready")
}

let headless = CommandLine.arguments.contains("--headless")
testCrashPolicy()
testHomeOriginIsolation()
testHealthIcons()
if !headless {
    testOpenFlowAppearsInDock()
}
testReadyMenu()
testNeedsYouAndStoppedMenus()
testMenuEmptyStatusFallsBackToMicrophone()
testMenuCommandsHaveRequestIDs()
testCoreReadyState()
testNotificationsAndPermissionFix()
if failures.isEmpty {
    print("Flow.app native tests passed")
} else {
    for failure in failures { print("FAIL: \(failure)") }
    exit(1)
}
