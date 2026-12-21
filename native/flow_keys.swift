//  flow_keys.swift — Flow's hands on macOS, as a process Flow talks to over a pipe.
//
//  Windows has `RegisterHotKey`, a `WH_KEYBOARD_LL` hook and `SendInput`, all reachable
//  from stdlib ctypes. The Mac equivalents are a `CGEventTap`, `NSWorkspace` and
//  `CGEventPost`, and driving a CFRunLoop from Python through ctypes is the fragile path
//  docs/mac-plan.md rejected: a crash there takes the interpreter with it. So this is
//  `flow_stt.swift`'s shape again — one small binary, compiled on first use by
//  `flow/keys_mac.py`, R16 untouched, every Objective-C API on the far side of a pipe
//  where a crash is an exit code.
//
//  Build:
//      swiftc -O -parse-as-library -o flow-keys native/flow_keys.swift
//
//  Two ways to run it:
//
//      flow-keys --check     one line, `listen=0|1 post=0|1`, and exit. Asks the OS
//                            whether Input Monitoring and Accessibility are granted,
//                            using the *preflight* calls, which never show a prompt.
//
//      flow-keys [--no-tap]  serve. Lines out, commands in, until stdin closes.
//
//  **What it writes (stdout, one line each).** Facts, never keystrokes:
//
//      access listen=1 post=0     what the OS said at start, preflight only
//      keys ready|denied|refused|off
//                                 whether the tap is running, and if not, why:
//                                 `denied` is Input Monitoring not granted (no tap was
//                                 even attempted, so no prompt), `refused` is a tap the
//                                 OS would not create, `off` is `--no-tap`
//      d <mod> / u <mod>          a modifier went down / up: ctrl, alt, shift, win
//      k / K                      some other key went down / up — never which one
//      c <window>                 an ordinary click moved the caret, over that window
//      b <button> / B <button>    a mouse side/middle or headset call button went down/up
//      app <pid> <bundle> <name>  an app came to the front (`-` for no bundle id)
//      h <n>                      shortcut number n was pressed (a Carbon hot key:
//                                 macOS kept the key, no app received it)
//      vo 0|1                     VoiceOver is off / on, at start and on every change
//      ok <id> / no <id> <why>    the answer to a `paste`
//
//  **The privacy line is the one `flow/hotkey.py` draws for its hook, drawn in the same
//  place.** A key that is not a modifier is reported as `k` and nothing else: no key
//  code, no character, no count. The tap is listen-only (`.listenOnly`), so it cannot
//  swallow, delay or alter anything — Ctrl and Cmd are real keys with real jobs and
//  Flow does not get to keep them.
//
//  **What it reads (stdin).**
//
//      paste <id> <pid> <submit 0|1> [<back> <window> <v 0|1>]
//                                 bring that app to the front if it is not, wait for
//                                 hands off the modifiers, post Cmd-V (and Return when
//                                 asked). The clipboard is already Flow's by then — the
//                                 Python side writes it, so the terminal guard and the
//                                 restore stay in one language.
//                                 The long form takes a paste back first: `back`
//                                 Backspaces, posted only while window number `window`
//                                 is the front app's front window, then the Cmd-V
//                                 unless `v` is 0 (a take-back with nothing after it).
//
//      hotkey s<n> <mods> <key>   take a shortcut as number n: `mods` are Flow's bits
//                                 (1 alt, 2 ctrl, 4 shift, 8 win), `key` a name
//                                 (space, enter, esc, backslash, semicolon, a letter or
//                                 a digit) found on the layout in use. `ok s<n>`, or
//                                 `no s<n> taken|key|usage`.
//      unhotkey s<n>              give shortcut n back. `ok s<n>`.
//      clip <id> <save 0|1> <b64> put this UTF-8 text (base64) on the pasteboard.
//                                 With `save`, what was there first is kept — every
//                                 item, every type, images and files included — unless
//                                 a restore is still owed, which it inherits (two quick
//                                 sends borrow once). `ok <id>`.
//      restore <id> <ms>          put the kept pasteboard back in `ms`, if nobody has
//                                 copied since (the change count says). `ok <id>` at
//                                 once; `kept` later when somebody had copied.
//      forget <id>                keep nothing: the text stays on purpose. `ok <id>`.
//      shot <id> <window> <b64> <edge>
//                                 picture window number <window> (ScreenCaptureKit) as a
//                                 PNG at this path (base64 UTF-8), its long edge at most
//                                 <edge> pixels. `ok <id>`, or `no <id> screen` (Screen
//                                 Recording is off: asked for here, the first time, and
//                                 never at launch), `gone`, `blank`, `write`, `old`.
//
//  **Shortcuts are Carbon hot keys** (decisions.md 2026-12-09, "Mac parity, planned"):
//  `RegisterEventHotKey` takes its key the way Windows' `RegisterHotKey` does, needs no
//  permission, and leaves the tap above listen-only. Carbon delivers them through the
//  application event loop, which is why this process runs `NSApplication` (with no Dock
//  icon) rather than a bare run loop.
//
//  End of input is the way out: Flow closing the pipe, or Flow dying, both end this.

import AppKit
import ApplicationServices
import Carbon
import Carbon.HIToolbox
import Foundation
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

/// What every event this process posts carries in its user-data field — "FLOW" in
/// ASCII, the same mark `flow/inject.py` puts in `dwExtraInfo` on Windows and for the
/// same reason: the tap must not mistake Flow's own Cmd-V for a person's key, which
/// would break a hold that is still forming.
let INPUT_MARK: Int64 = 0x464C_4F57

/// How long a paste waits for the target to come to the front, and for the hand to come
/// off the modifiers. Neither is measured on a Mac yet; both are bounds rather than
/// tuning, chosen so a send that cannot happen says so inside a second.
let FRONT_WAIT: TimeInterval = 0.8
let HANDS_WAIT: TimeInterval = 1.0

// The device-dependent modifier bits (IOKit's NX_DEVICE*KEYMASK). The generic
// `.maskControl` stays set while *either* Control is down, so releasing the left one
// with the right one held would never read as an `up` — the sided bits are what say
// which physical key moved.
let DEV_LCTL: UInt64 = 0x0000_0001
let DEV_LSHIFT: UInt64 = 0x0000_0002
let DEV_RSHIFT: UInt64 = 0x0000_0004
let DEV_LCMD: UInt64 = 0x0000_0008
let DEV_RCMD: UInt64 = 0x0000_0010
let DEV_LALT: UInt64 = 0x0000_0020
let DEV_RALT: UInt64 = 0x0000_0040
let DEV_RCTL: UInt64 = 0x0000_2000
let DEV_ALL = DEV_LCTL | DEV_LSHIFT | DEV_RSHIFT | DEV_LCMD | DEV_RCMD | DEV_LALT
    | DEV_RALT | DEV_RCTL

/// Flow's modifier names, which are Windows' names: `win` is Command and `alt` is
/// Option. One vocabulary on both sides of the pipe and in profile.json, so a chord
/// written on one machine means the same two physical keys on the other — Command sits
/// where Windows keyboards put Win, and macOS maps a PC keyboard's Win key to it.
let MODS: [(name: String, sided: UInt64, generic: CGEventFlags)] = [
    ("ctrl", DEV_LCTL | DEV_RCTL, .maskControl),
    ("alt", DEV_LALT | DEV_RALT, .maskAlternate),
    ("shift", DEV_LSHIFT | DEV_RSHIFT, .maskShift),
    ("win", DEV_LCMD | DEV_RCMD, .maskCommand),
]

/// Fn/Globe and Caps Lock arrive as `flagsChanged` too. Fn is reported by name, `d fn` /
/// `u fn`, because it is Flow's Mac talk key (decisions.md 2026-12-08: FreeFlow's "hold
/// Fn to talk", and a key needs no click to hold). Caps Lock toggles, so it stays
/// "something else".
let KEY_FN: Int64 = 0x3F
let KEY_GLOBE: Int64 = 0xB3
let KEY_CAPS: Int64 = 0x39
let KEY_RETURN: CGKeyCode = 36
let KEY_DELETE: CGKeyCode = 51
/// `inject.TAKE_BACK_MAX`: the most one take-back may post, checked on both sides.
let BACK_MAX = 800
let KEY_ANSI_V: CGKeyCode = 9
let SYSTEM_DEFINED = CGEventType(rawValue: 14)!

// -- output -------------------------------------------------------------------------

/// Every line goes through here, on the main thread, flushed. The tap callback, the
/// workspace observer and the paste all run on the main run loop, so one writer needs
/// no lock — and a line Python waits for must not sit in a stdio buffer.
func emit(_ line: String) {
    try? FileHandle.standardOutput.write(contentsOf: Data((line + "\n").utf8))
}

func die(_ message: String, _ code: Int32 = 1) -> Never {
    try? FileHandle.standardError.write(contentsOf: Data(("flow-keys: " + message + "\n").utf8))
    exit(code)
}

// -- what the OS has granted, without asking ------------------------------------------

/// Input Monitoring, for a listen-only tap. The preflight call reports and never
/// prompts — `CGRequestListenEventAccess` is the one that prompts, and nothing here
/// calls it: a prompt is attributed to the terminal Flow was started from, and Flow
/// sends people to System Settings with the exact path instead (`keys_mac.DENIED_LINE`).
func canListen() -> Bool { CGPreflightListenEventAccess() }

/// Accessibility, for posting Cmd-V. `AXIsProcessTrusted` is the no-prompt form;
/// `CGPreflightPostEventAccess` is the newer question with the same answer on current
/// systems, and either saying yes is enough.
func canPost() -> Bool { AXIsProcessTrusted() || CGPreflightPostEventAccess() }

// -- the tap ------------------------------------------------------------------------

final class Keys {
    var tap: CFMachPort?
    /// Which of Flow's modifiers are down, by name, as last reported. Compared against
    /// each `flagsChanged` so one line is written per change and none for a repeat.
    var held: [String: Bool] = ["ctrl": false, "alt": false, "shift": false, "win": false]
    var fnDown = false

    func modsFrom(_ flags: CGEventFlags) -> [String: Bool] {
        let raw = flags.rawValue
        // An event with no sided bits at all (some synthetic sources leave them out) is
        // read from the generic ones, so a program's Control counts as Control.
        let sided = (raw & DEV_ALL) != 0
        var out: [String: Bool] = [:]
        for m in MODS {
            out[m.name] = sided ? (raw & m.sided) != 0 : flags.contains(m.generic)
        }
        return out
    }

    func handle(_ type: CGEventType, _ event: CGEvent) {
        if event.getIntegerValueField(.eventSourceUserData) == INPUT_MARK { return }
        switch type {
        case .keyDown:
            // A held key repeats; one `k` already said everything Flow may know.
            if event.getIntegerValueField(.keyboardEventAutorepeat) != 0 { return }
            emit("k")
        case .keyUp:
            emit("K")
        case .leftMouseDown, .rightMouseDown:
            // An ordinary click can move the caret. Its window is all Flow may know.
            let name = type == .leftMouseDown ? "mouse1" : "mouse2"
            emit("b \(name) \(event.getIntegerValueField(.mouseEventWindowUnderMousePointer))")
            emit("c \(event.getIntegerValueField(.mouseEventWindowUnderMousePointer))")
        case .otherMouseDown, .otherMouseUp:
            let button = event.getIntegerValueField(.mouseEventButtonNumber)
            let names: [Int64: String] = [2: "mouse3", 3: "mouse4", 4: "mouse5"]
            if let name = names[button] {
                if type == .otherMouseDown {
                    emit("b \(name) \(event.getIntegerValueField(.mouseEventWindowUnderMousePointer))")
                } else {
                    emit("B \(name)")
                }
            } else if type == .otherMouseDown {
                emit("c \(event.getIntegerValueField(.mouseEventWindowUnderMousePointer))")
            }
        case SYSTEM_DEFINED:
            guard let media = NSEvent(cgEvent: event), media.subtype.rawValue == 8
            else { return }
            let data = media.data1
            let key = (data & 0xFFFF0000) >> 16
            let state = (data & 0xFF00) >> 8
            guard key == NX_KEYTYPE_PLAY else { return }
            if state == 0xA { emit("b headset_call") }
            else if state == 0xB { emit("B headset_call") }
        case .flagsChanged:
            let code = event.getIntegerValueField(.keyboardEventKeycode)
            if code == KEY_FN || code == KEY_GLOBE {
                let down = event.flags.contains(.maskSecondaryFn)
                if down != fnDown { fnDown = down; emit(down ? "d fn" : "u fn") }
                return
            }
            if code == KEY_CAPS { emit("k"); emit("K"); return }
            syncMods(from: event.flags)
        default:
            break
        }
    }

    func syncMods(from flags: CGEventFlags) {
        let now = modsFrom(flags)
        for m in MODS {
            let was = held[m.name] ?? false
            let isDown = now[m.name] ?? false
            if was != isDown {
                held[m.name] = isDown
                emit((isDown ? "d " : "u ") + m.name)
            }
        }
    }

    func resyncModifiers(from flags: CGEventFlags) {
        let fnNow = flags.contains(.maskSecondaryFn)
        if fnNow != fnDown {
            fnDown = fnNow
            emit(fnNow ? "d fn" : "u fn")
        }
        syncMods(from: flags)
    }

    /// Install a listen-only tap on the session, or say why there is none.
    ///
    /// Not attempted without Input Monitoring: creating a tap the process has no right
    /// to is what makes macOS raise its own prompt, and that prompt names the terminal
    /// rather than Flow. Preflight first, and a denial is a line, not a dialog.
    func start() -> String {
        guard canListen() else { return "denied" }
        let mask: CGEventMask = (1 << CGEventType.keyDown.rawValue)
            | (1 << CGEventType.keyUp.rawValue)
            | (1 << CGEventType.flagsChanged.rawValue)
            | (1 << CGEventType.leftMouseDown.rawValue)
            | (1 << CGEventType.rightMouseDown.rawValue)
            | (1 << CGEventType.otherMouseDown.rawValue)
            | (1 << CGEventType.otherMouseUp.rawValue)
            | (1 << SYSTEM_DEFINED.rawValue)
        let me = Unmanaged.passUnretained(self).toOpaque()
        guard let tap = CGEvent.tapCreate(
            tap: .cgSessionEventTap, place: .headInsertEventTap, options: .listenOnly,
            eventsOfInterest: mask,
            callback: { _, type, event, refcon in
                let keys = Unmanaged<Keys>.fromOpaque(refcon!).takeUnretainedValue()
                if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
                    // The OS turns a tap off when a callback is slow or on secure input
                    // transitions. Back on at once: a chord that silently stops working
                    // mid-session is the defect `CHORD_UNAVAILABLE` exists to prevent.
                    if let t = keys.tap { CGEvent.tapEnable(tap: t, enable: true) }
                    keys.resyncModifiers(from: CGEventSource.flagsState(.hidSystemState))
                    return Unmanaged.passUnretained(event)
                }
                keys.handle(type, event)
                return Unmanaged.passUnretained(event)
            },
            userInfo: me)
        else { return "refused" }
        self.tap = tap
        let source = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, tap, 0)
        CFRunLoopAddSource(CFRunLoopGetMain(), source, .commonModes)
        CGEvent.tapEnable(tap: tap, enable: true)
        // What is held right now, so a chord already down when Flow starts is known.
        resyncModifiers(from: CGEventSource.flagsState(.hidSystemState))
        return "ready"
    }
}

// -- which app is in front ----------------------------------------------------------

func sanitizeBundleID(_ raw: String?) -> String {
    guard let raw, !raw.isEmpty else { return "-" }
    var out: [Character] = []
    out.reserveCapacity(raw.unicodeScalars.count)
    for s in raw.unicodeScalars {
        if CharacterSet.controlCharacters.contains(s) || CharacterSet.newlines.contains(s)
            || s.value == 0x2028 || s.value == 0x2029 {
            continue
        }
        if CharacterSet.whitespaces.contains(s) {
            out.append("_")
        } else {
            out.append(Character(s))
        }
    }
    return out.isEmpty ? "-" : String(out)
}

func describe(_ app: NSRunningApplication) -> String {
    // Spaces in a bundle id are impossible and in a name are common; the name goes last
    // so the Python side can split on the first three spaces and keep the rest whole.
    let bundle = sanitizeBundleID(app.bundleIdentifier)
    // Every control and line-separator character becomes a space, not just "\n": the
    // Python side reads with universal newlines, so a "\r" in an app's name would end
    // the line and let the rest pose as a key or paste answer (review 2026-12-06).
    let name = String((app.localizedName ?? "").unicodeScalars.map { s -> Character in
        (CharacterSet.controlCharacters.contains(s) || CharacterSet.newlines.contains(s)
            || s.value == 0x2028 || s.value == 0x2029) ? " " : Character(s)
    })
    return "app \(app.processIdentifier) \(bundle) \(name)"
}

func watchFront() {
    if let app = NSWorkspace.shared.frontmostApplication { emit(describe(app)) }
    NSWorkspace.shared.notificationCenter.addObserver(
        forName: NSWorkspace.didActivateApplicationNotification, object: nil,
        queue: .main
    ) { note in
        if let app = note.userInfo?[NSWorkspace.applicationUserInfoKey]
            as? NSRunningApplication {
            emit(describe(app))
        }
    }
}

// -- the paste ----------------------------------------------------------------------

/// Spin the run loop until `done` says yes or `limit` passes. The run loop rather than
/// a sleep, because `frontmostApplication` is updated by the same notifications this
/// process is waiting on, and a blocked main thread would never see the answer.
func wait(_ limit: TimeInterval, until done: () -> Bool) -> Bool {
    let deadline = Date().addingTimeInterval(limit)
    while Date() < deadline {
        if done() { return true }
        RunLoop.main.run(until: Date().addingTimeInterval(0.01))
    }
    return done()
}

func frontPid() -> pid_t { NSWorkspace.shared.frontmostApplication?.processIdentifier ?? -1 }

func liveFrontPid() -> pid_t {
    if AXIsProcessTrusted() {
        let system = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(system, 0.15)
        var focused: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(
            system, kAXFocusedApplicationAttribute as CFString, &focused
        )
        if err == .success, let raw = focused, CFGetTypeID(raw) == AXUIElementGetTypeID() {
            let appEl = unsafeBitCast(raw, to: AXUIElement.self)
            var pid: pid_t = -1
            if AXUIElementGetPid(appEl, &pid) == .success, pid > 0 {
                return pid
            }
        }
    }
    return frontPid()
}

/// Any of Command, Control, Option or Shift physically down. A Cmd-V posted while the
/// hand that just released the chord is still on Control arrives as Ctrl-Cmd-V, which
/// is not a paste anywhere — `ui.modifiers_held` is the same wait on Windows.
func handsOnModifiers() -> Bool {
    let flags = CGEventSource.flagsState(.hidSystemState)
    return !flags.intersection([.maskCommand, .maskControl, .maskAlternate, .maskShift])
        .isEmpty
}

/// The key that types "v" with Command held, on the layout in use. Keycode 9 is "v"
/// only on QWERTY-shaped layouts; on Dvorak it is ".", and Cmd-. is "cancel" in half the
/// apps on a Mac. Asked with Command held because "Dvorak - QWERTY ⌘" exists precisely
/// to put Command shortcuts back on QWERTY positions, and an unmodified lookup would get
/// that layout wrong. Falls back to 9 when the layout carries no table (some input
/// methods do not).
func keyForV() -> CGKeyCode { keyFor(0x76, command: true) ?? KEY_ANSI_V }

func unicodeLayoutData() -> Data? {
    if let source = TISCopyCurrentKeyboardLayoutInputSource()?.takeRetainedValue(),
       let raw = TISGetInputSourceProperty(source, kTISPropertyUnicodeKeyLayoutData) {
        return Unmanaged<CFData>.fromOpaque(raw).takeUnretainedValue() as Data
    }
    if let ascii = TISCopyCurrentASCIICapableKeyboardLayoutInputSource()?.takeRetainedValue(),
       let raw = TISGetInputSourceProperty(ascii, kTISPropertyUnicodeKeyLayoutData) {
        return Unmanaged<CFData>.fromOpaque(raw).takeUnretainedValue() as Data
    }
    return nil
}

/// The key that types `char` on the layout in use, with Command held or not; nil when
/// the layout carries no table or no key types it. `keyForV`'s lookup, for any key.
func keyFor(_ char: UniChar, command: Bool) -> CGKeyCode? {
    guard let data = unicodeLayoutData() else { return nil }
    return data.withUnsafeBytes { buf -> CGKeyCode? in
        guard let layout = buf.baseAddress?.assumingMemoryBound(to: UCKeyboardLayout.self)
        else { return nil }
        let mods = command ? UInt32((cmdKey >> 8) & 0xFF) : 0
        for code in 0..<128 {
            var dead: UInt32 = 0
            var length = 0
            var chars = [UniChar](repeating: 0, count: 4)
            let status = UCKeyTranslate(
                layout, UInt16(code), UInt16(kUCKeyActionDown), mods,
                UInt32(LMGetKbdType()), OptionBits(kUCKeyTranslateNoDeadKeysBit),
                &dead, chars.count, &length, &chars)
            if status == noErr && length == 1 && chars[0] == char { return CGKeyCode(code) }
        }
        return nil
    }
}

// -- shortcuts ----------------------------------------------------------------------

/// "FLOW", as the signature every hot key of this process carries.
let HOTKEY_SIGNATURE: OSType = 0x464C_4F57
var hotKeys: [UInt32: EventHotKeyRef] = [:]

/// The key for one of Flow's key names. Space, Return and Escape are fixed keys on every
/// layout; the rest are characters, found where the layout in use puts them, the way a
/// Windows virtual key names a character rather than a position.
func shortcutKey(_ name: String) -> UInt32? {
    switch name {
    case "space": return 49
    case "enter": return 36
    case "esc": return 53
    case "backslash": return keyFor(0x5C, command: false).map { UInt32($0) } ?? 42
    case "semicolon": return keyFor(0x3B, command: false).map { UInt32($0) } ?? 41
    default:
        guard name.count == 1, let c = name.lowercased().utf16.first,
              (c >= 0x61 && c <= 0x7A) || (c >= 0x30 && c <= 0x39)
        else { return nil }
        return keyFor(c, command: false).map { UInt32($0) }
    }
}

/// Flow's modifier bits (Windows' MOD_ALT 1, MOD_CONTROL 2, MOD_SHIFT 4, MOD_WIN 8) as
/// Carbon's: Alt is Option and Win is Command.
func carbonMods(_ bits: Int) -> UInt32 {
    var out: UInt32 = 0
    if bits & 1 != 0 { out |= UInt32(optionKey) }
    if bits & 2 != 0 { out |= UInt32(controlKey) }
    if bits & 4 != 0 { out |= UInt32(shiftKey) }
    if bits & 8 != 0 { out |= UInt32(cmdKey) }
    return out
}

func installHotKeyHandler() {
    var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard),
                             eventKind: UInt32(kEventHotKeyPressed))
    InstallEventHandler(GetApplicationEventTarget(), { _, event, _ -> OSStatus in
        var id = EventHotKeyID()
        let status = GetEventParameter(
            event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID),
            nil, MemoryLayout<EventHotKeyID>.size, nil, &id)
        if status == noErr && id.signature == HOTKEY_SIGNATURE { emit("h \(id.id)") }
        return noErr
    }, 1, &spec, nil, nil)
}

/// `hotkey s<n> <mods> <key>`: nil when it is taken, else the refusal's word.
func takeHotKey(_ n: UInt32, mods: Int, key: String) -> String? {
    // Only the short-lived transform cancellation binding can own bare Escape.
    let cancelRewrite = n == 0 && mods == 0 && key == "esc"
    guard cancelRewrite || (1...15).contains(mods) else { return "usage" }
    guard let code = shortcutKey(key) else { return "key" }
    if let old = hotKeys.removeValue(forKey: n) { UnregisterEventHotKey(old) }
    var ref: EventHotKeyRef?
    let status = RegisterEventHotKey(code, carbonMods(mods),
                                     EventHotKeyID(signature: HOTKEY_SIGNATURE, id: n),
                                     GetApplicationEventTarget(), 0, &ref)
    guard status == noErr, let ref else { return "taken" }
    hotKeys[n] = ref
    return nil
}

func giveHotKey(_ n: UInt32) {
    if let old = hotKeys.removeValue(forKey: n) { UnregisterEventHotKey(old) }
}

// -- the clipboard ------------------------------------------------------------------

/// What the pasteboard held before Flow wrote to it: each item's types and bytes.
var savedBoard: [[(NSPasteboard.PasteboardType, Data)]]? = nil
/// The pasteboard's change count right after Flow's own write: anything else means
/// somebody copied, and what they copied wins.
var ourChange = -1
var restoreTimer: Timer? = nil
var deferredRestore = false
var deferredClipboardCommands: [String] = []

func snapshot(_ pb: NSPasteboard) -> [[(NSPasteboard.PasteboardType, Data)]] {
    (pb.pasteboardItems ?? []).map { item in
        item.types.compactMap { t in item.data(forType: t).map { (t, $0) } }
    }
}

func clip(_ text: String, save: Bool) -> Bool {
    let pb = NSPasteboard.general
    restoreTimer?.invalidate()
    restoreTimer = nil
    deferredRestore = false
    let owed = savedBoard != nil && pb.changeCount == ourChange
    let previous = (!save || owed) ? nil : snapshot(pb)
    pb.clearContents()
    let item = NSPasteboardItem()
    item.setString(text, forType: .string)
    item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
    item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.TransientType"))
    item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.AutoGeneratedType"))
    guard pb.writeObjects([item]) else {
        return false
    }
    if !save {
        savedBoard = nil
    } else if !owed {
        savedBoard = previous
    }
    ourChange = pb.changeCount
    return true
}

func performRestore() {
    restoreTimer = nil
    deferredRestore = false
    guard let saved = savedBoard else { return }
    savedBoard = nil
    let pb = NSPasteboard.general
    guard pb.changeCount == ourChange else { emit("kept"); return }
    pb.clearContents()
    let transientType = NSPasteboard.PasteboardType("org.nspasteboard.TransientType")
    let items = saved.map { pairs -> NSPasteboardItem in
        let item = NSPasteboardItem()
        for (t, d) in pairs { item.setData(d, forType: t) }
        if !pairs.contains(where: { $0.0 == transientType }) {
            item.setData(Data(), forType: transientType)
        }
        return item
    }
    if !items.isEmpty { _ = pb.writeObjects(items) }
}

func restoreClip(after ms: Int) {
    restoreTimer?.invalidate()
    deferredRestore = false
    restoreTimer = Timer.scheduledTimer(withTimeInterval: Double(ms) / 1000.0,
                                        repeats: false) { _ in
        if pasting {
            restoreTimer = nil
            deferredRestore = true
            return
        }
        performRestore()
    }
}

func forgetClip() {
    restoreTimer?.invalidate()
    restoreTimer = nil
    deferredRestore = false
    savedBoard = nil
}

// -- Ask's eye ----------------------------------------------------------------------

func shot(_ ident: String, window: CGWindowID, path: String, edge: Int) {
    guard CGPreflightScreenCaptureAccess() else {
        // The first time, macOS shows its own dialog naming Flow; after that this only
        // says no, and System Settings is the way back.
        _ = CGRequestScreenCaptureAccess()
        emit("no \(ident) screen")
        return
    }
    guard #available(macOS 14.0, *) else { emit("no \(ident) old"); return }
    Task {
        let why = await picture(window: window, path: path, edge: edge)
        DispatchQueue.main.async { emit(why == nil ? "ok \(ident)" : "no \(ident) \(why!)") }
    }
}

@available(macOS 14.0, *)
func picture(window: CGWindowID, path: String, edge: Int) async -> String? {
    var target: SCWindow?
    if let onScreen = try? await SCShareableContent.excludingDesktopWindows(
        false, onScreenWindowsOnly: true) {
        target = onScreen.windows.first(where: { $0.windowID == window })
    }
    if target == nil,
       let all = try? await SCShareableContent.excludingDesktopWindows(
           false, onScreenWindowsOnly: false) {
        target = all.windows.first(where: { $0.windowID == window })
    }
    guard let target else { return "gone" }
    let filter = SCContentFilter(desktopIndependentWindow: target)
    let config = SCStreamConfiguration()
    let scale = Double(filter.pointPixelScale)
    var w = Double(target.frame.width) * scale
    var h = Double(target.frame.height) * scale
    let long = max(w, h)
    if long > Double(edge) { w *= Double(edge) / long; h *= Double(edge) / long }
    config.width = max(1, Int(w.rounded()))
    config.height = max(1, Int(h.rounded()))
    config.showsCursor = false
    config.ignoreShadowsSingleWindow = true
    let image: CGImage
    do {
        image = try await SCScreenshotManager.captureImage(contentFilter: filter,
                                                           configuration: config)
    } catch {
        // -3801: the person said no to Screen Recording. Anything else (a locked
        // screen, a window that blocks capture) is a picture that did not come.
        return (error as NSError).code == -3801 ? "screen" : "blank"
    }
    let url = URL(fileURLWithPath: path)
    guard let out = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString,
                                                    1, nil) else { return "write" }
    CGImageDestinationAddImage(out, image, nil)
    return CGImageDestinationFinalize(out) ? nil : "write"
}

// -- VoiceOver ----------------------------------------------------------------------

/// Kept for as long as the process runs: dropping it ends the observation.
var voiceOverWatch: NSKeyValueObservation?

/// Control+Option is VoiceOver's own modifier, so Flow gives its ctrl+opt shortcuts up
/// while VoiceOver runs (decisions.md 2026-12-09). This says when; Python decides what.
func watchVoiceOver() {
    voiceOverWatch = NSWorkspace.shared.observe(\.isVoiceOverEnabled,
                                                options: [.initial, .new]) { ws, _ in
        let on = ws.isVoiceOverEnabled
        DispatchQueue.main.async { emit("vo \(on ? 1 : 0)") }
    }
}

/// The front app's frontmost ordinary window, by number: `windows_mac.front_window`'s
/// rule (layer 0, bigger than a sliver), asked here so the check and the Backspaces it
/// guards happen in the same turn of the run loop. 0 when it has none on screen.
func frontWindow(_ targetPid: pid_t? = nil) -> Int {
    let pid = targetPid ?? liveFrontPid()
    guard pid > 0,
          let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                                kCGNullWindowID) as? [[String: Any]]
    else { return 0 }
    for row in rows {
        guard (row[kCGWindowOwnerPID as String] as? Int).map({ pid_t($0) }) == pid,
              (row[kCGWindowLayer as String] as? Int) == 0,
              let bounds = row[kCGWindowBounds as String] as? [String: Any],
              let w = bounds["Width"] as? Double, let h = bounds["Height"] as? Double,
              w > 1, h > 1,
              let number = row[kCGWindowNumber as String] as? Int
        else { continue }
        return number
    }
    return 0
}

func post(_ key: CGKeyCode, command: Bool, source: CGEventSource? = nil) -> Bool {
    guard let source = source ?? CGEventSource(stateID: .privateState),
          let down = CGEvent(keyboardEventSource: source, virtualKey: key, keyDown: true),
          let up = CGEvent(keyboardEventSource: source, virtualKey: key, keyDown: false)
    else { return false }
    // A private source, and flags set outright, so what the target reads is exactly
    // Cmd (or nothing) rather than whatever the combined session state holds.
    // A Command flag on key-up leaves hidSystemState reporting Command
    // until another keyboard event. A second paste can then refuse itself.
    down.flags = command ? .maskCommand : []
    up.flags = []
    for event in [down, up] {
        event.setIntegerValueField(.eventSourceUserData, value: INPUT_MARK)
    }
    down.post(tap: .cghidEventTap)
    up.post(tap: .cghidEventTap)
    return true
}

/// Bring `pid` forward if Flow's own window took the front, then paste into it.
///
/// The answer is one word, and `keys_mac.PASTE_REASONS` turns each into the sentence:
/// `gone` (the app quit), `front` (it would not come forward, or something else did
/// before the Cmd-V — nothing was pasted), `held` (a modifier stayed down), `access`
/// (no Accessibility), `submit` (pasted, but the window changed before the Return),
/// `window` (a take-back whose window is no longer the one in front: nothing was
/// deleted and nothing pasted).
///
/// `back` Backspaces go first, and only after the last look at the front window: a
/// Backspace posted into the wrong window deletes somebody else's words, which is the
/// worst thing this function could do, so the check is here, next to the keys, and not
/// in Python a pipe away.
func paste(pid: pid_t, submit: Bool, back: Int = 0, window: Int = 0,
           v: Bool = true) -> String? {
    guard let app = NSRunningApplication(processIdentifier: pid), !app.isTerminated
    else { return "gone" }
    guard canPost() else { return "access" }
    if liveFrontPid() != pid {
        // Cooperative activation (macOS 14+) may decline a request from a background
        // process, which this is. LaunchServices activating an app that is already
        // running is treated as the user's intent, so it is the second try rather than
        // a retry of the first.
        _ = app.activate()
        if !wait(FRONT_WAIT / 2, until: { liveFrontPid() == pid }), let url = app.bundleURL {
            let config = NSWorkspace.OpenConfiguration()
            config.activates = true
            NSWorkspace.shared.openApplication(at: url, configuration: config) { _, _ in }
        }
        guard wait(FRONT_WAIT, until: { liveFrontPid() == pid }) else { return "front" }
    }
    guard wait(HANDS_WAIT, until: { !handsOnModifiers() }) else { return "held" }
    // Asked again after the waits, which is where another window could have come
    // forward: the payload was prepared for this app and must not land in another.
    guard liveFrontPid() == pid else { return "front" }
    if window != 0 || back > 0 {
        guard window != 0, frontWindow() == window else { return "window" }
    }
    if IsSecureEventInputEnabled() { return "secure" }
    if back > 0 {
        guard let source = CGEventSource(stateID: .privateState) else { return "access" }
        for _ in 0..<back {
            guard post(KEY_DELETE, command: false, source: source) else { return "access" }
        }
    }
    if !v { return nil }
    if back > 0 {
        _ = wait(0.02, until: { false })
    }
    guard liveFrontPid() == pid else { return back > 0 ? "window" : "front" }
    if window != 0 {
        guard frontWindow(pid) == window else { return "window" }
    }
    if IsSecureEventInputEnabled() { return "secure" }
    guard post(keyForV(), command: true) else { return "access" }
    if submit {
        // The paste lands first; without the gap both events can arrive in one turn
        // of the target's run loop and the Return can win.
        _ = wait(0.05, until: { false })
        guard liveFrontPid() == pid, window == 0 || frontWindow(pid) == window else { return "submit" }
        _ = post(KEY_RETURN, command: false)
    }
    return nil
}

// -- commands -----------------------------------------------------------------------

/// True while a paste is being carried out. Main thread only.
var pasting = false

func command(_ line: String) {
    let parts = line.split(separator: " ").map(String.init)
    if parts.first == "shot" {
        guard parts.count == 5, let window = UInt32(parts[2]), let edge = Int(parts[4]),
              edge > 0, let data = Data(base64Encoded: parts[3]),
              let path = String(data: data, encoding: .utf8)
        else { emit("no \(parts.count > 1 ? parts[1] : "?") usage"); return }
        shot(parts[1], window: window, path: path, edge: edge)
        return
    }
    if let verb = parts.first, ["clip", "restore", "forget"].contains(verb) {
        if pasting {
            deferredClipboardCommands.append(line)
            return
        }
        guard parts.count >= 2 else { return }
        let ident = parts[1]
        switch verb {
        case "clip":
            guard parts.count == 4, ["0", "1"].contains(parts[2]),
                  let data = Data(base64Encoded: parts[3]),
                  let text = String(data: data, encoding: .utf8)
            else { emit("no \(ident) usage"); return }
            guard clip(text, save: parts[2] == "1") else {
                emit("no \(ident) clip")
                return
            }
        case "restore":
            guard parts.count == 3, let ms = Int(parts[2]), ms >= 0
            else { emit("no \(ident) usage"); return }
            restoreClip(after: ms)
        default:
            forgetClip()
        }
        emit("ok \(ident)")
        return
    }
    if let verb = parts.first, verb == "hotkey" || verb == "unhotkey" {
        guard parts.count >= 2 else { return }
        let ident = parts[1]
        guard ident.hasPrefix("s"), let n = UInt32(ident.dropFirst()) else {
            emit("no \(ident) usage")
            return
        }
        if verb == "unhotkey" {
            giveHotKey(n)
            emit("ok \(ident)")
        } else if parts.count == 4, let mods = Int(parts[2]) {
            if let why = takeHotKey(n, mods: mods, key: parts[3]) {
                emit("no \(ident) \(why)")
            } else {
                emit("ok \(ident)")
            }
        } else {
            emit("no \(ident) usage")
        }
        return
    }
    let long = parts.count == 7
    guard parts.count == 4 || long, parts[0] == "paste", let pid = pid_t(parts[2]),
          !long || (Int(parts[4]).map { (0...BACK_MAX).contains($0) } ?? false
                    && Int(parts[5]) != nil && ["0", "1"].contains(parts[6]))
    else {
        if let first = parts.first, first == "paste", parts.count > 1 {
            emit("no \(parts[1]) usage")
        }
        return
    }
    // `wait` spins the main run loop, which also runs queued commands: without this a
    // second paste could start inside the first (review 2026-12-06).
    if pasting {
        emit("no \(parts[1]) busy")
        return
    }
    if restoreTimer != nil {
        restoreTimer?.invalidate()
        restoreTimer = nil
        deferredRestore = true
    }
    pasting = true
    let why = long
        ? paste(pid: pid, submit: parts[3] == "1", back: Int(parts[4])!,
                window: Int(parts[5])!, v: parts[6] == "1")
        : paste(pid: pid, submit: parts[3] == "1")
    pasting = false
    if let why = why {
        emit("no \(parts[1]) \(why)")
    } else {
        emit("ok \(parts[1])")
    }
    let queued = deferredClipboardCommands
    deferredClipboardCommands.removeAll()
    for cmd in queued {
        command(cmd)
    }
    if deferredRestore {
        performRestore()
    }
}

func readCommands() {
    // Off the main thread, because `readLine` blocks; each command is handed to the main
    // run loop, where the tap and the observer already live, so all output stays in
    // order and on one thread.
    Thread.detachNewThread {
        while let line = readLine() {
            DispatchQueue.main.async { command(line.trimmingCharacters(in: .whitespaces)) }
        }
        // Flow closed the pipe, or died. Either way there is nobody to talk to.
        DispatchQueue.main.async { exit(0) }
    }
}

@main
struct FlowKeys {
    /// Arguments are checked before anything is asked of the OS, for `flow_stt`'s
    /// reason: a typo must not reach TCC, and CI must be able to run the usage line.
    static func main() {
        signal(SIGPIPE, SIG_IGN)
        let args = Array(CommandLine.arguments.dropFirst())
        if args == ["--check"] {
            print("listen=\(canListen() ? 1 : 0) post=\(canPost() ? 1 : 0)")
            return
        }
        guard args.isEmpty || args == ["--no-tap"] else {
            die("usage: flow-keys [--check | --no-tap]", 2)
        }
        emit("access listen=\(canListen() ? 1 : 0) post=\(canPost() ? 1 : 0)")
        // An application, with no Dock icon and no menu: Carbon delivers hot keys through
        // the application event loop, which a bare run loop never pumps.
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let keys = Keys()
        emit("keys " + (args == ["--no-tap"] ? "off" : keys.start()))
        installHotKeyHandler()
        watchFront()
        watchVoiceOver()
        readCommands()
        // The keys object is owned by the tap's refcon for as long as the loop runs.
        withExtendedLifetime(keys) { app.run() }
    }
}
