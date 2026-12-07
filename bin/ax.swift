// ax.swift - minimal macOS accessibility driver for Ableton Live.
//
// Build with bin/build-ax.sh, then drive a worker by pid:
//
//   ax <pid> tree "Export Audio/Video" 4
//   ax <pid> focusd "Export Audio/Video" AXPopUpButton "Rendered Track Chooser"
//   ax <pid> key down
//   ax <pid> pressd "Export Audio/Video" AXButton "Export"
//
// Live's custom controls report success for AXUIElementSetAttributeValue but
// ignore the value. Real control means focusing the element and posting key
// events to the pid with CGEventPostToPid, which works on a background window
// without activating the app. Commands: tree, act, frame, press, focus, set,
// setn, pressd, focusd, setd, key, type, mouse, trusted.
//
// This is the source. Build it locally; the compiled binary is not shipped.

import Foundation
import ApplicationServices

func attr(_ e: AXUIElement, _ a: String) -> CFTypeRef? {
    var v: CFTypeRef?
    let err = AXUIElementCopyAttributeValue(e, a as CFString, &v)
    return err == .success ? v : nil
}

func str(_ e: AXUIElement, _ a: String) -> String {
    if let s = attr(e, a) as? String { return s }
    return ""
}

func kids(_ e: AXUIElement) -> [AXUIElement] {
    return (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? []
}

func appElement(_ pid: pid_t) -> AXUIElement {
    return AXUIElementCreateApplication(pid)
}

func windows(_ app: AXUIElement) -> [AXUIElement] {
    return (attr(app, kAXWindowsAttribute) as? [AXUIElement]) ?? []
}

func findWindow(_ app: AXUIElement, _ needle: String) -> AXUIElement? {
    for w in windows(app) {
        let t = str(w, kAXTitleAttribute)
        if t.contains(needle) { return w }
    }
    return nil
}

func resolve(_ root: AXUIElement, _ path: String) -> AXUIElement? {
    var cur = root
    for part in path.split(separator: ".") {
        guard let i = Int(part) else { return nil }
        let ks = kids(cur)
        guard i >= 0 && i < ks.count else { return nil }
        cur = ks[i]
    }
    return cur
}

func walk(_ e: AXUIElement, _ depth: Int, _ path: String, _ maxDepth: Int) {
    if depth > maxDepth { return }
    let pad = String(repeating: "  ", count: depth)
    let role = str(e, kAXRoleAttribute)
    let title = str(e, kAXTitleAttribute)
    let desc = str(e, kAXDescriptionAttribute)
    var val = ""
    if let v = attr(e, kAXValueAttribute) {
        val = "\(v)"
    }
    let focused = (attr(e, kAXFocusedAttribute) as? Bool) ?? false
    print("\(pad)\(path) \(role) title=\(title) desc=\(desc) value=\(val)\(focused ? " FOCUSED" : "")")
    for (i, k) in kids(e).enumerated() {
        walk(k, depth + 1, path.isEmpty ? "\(i)" : "\(path).\(i)", maxDepth)
    }
}


func pointAttr(_ e: AXUIElement, _ a: String) -> CGPoint? {
    guard let v = attr(e, a) else { return nil }
    var p = CGPoint.zero
    if AXValueGetValue(v as! AXValue, .cgPoint, &p) { return p }
    return nil
}

func sizeAttr(_ e: AXUIElement, _ a: String) -> CGSize? {
    guard let v = attr(e, a) else { return nil }
    var s = CGSize.zero
    if AXValueGetValue(v as! AXValue, .cgSize, &s) { return s }
    return nil
}

func findByDesc(_ root: AXUIElement, _ role: String, _ needle: String) -> AXUIElement? {
    var queue: [AXUIElement] = [root]
    var guardCount = 0
    while !queue.isEmpty && guardCount < 5000 {
        let cur = queue.removeFirst()
        guardCount += 1
        let r = str(cur, kAXRoleAttribute)
        let d = str(cur, kAXDescriptionAttribute)
        if r == role && d.contains(needle) { return cur }
        queue.append(contentsOf: kids(cur))
    }
    return nil
}

let args = CommandLine.arguments
guard args.count >= 3 else {
    print("usage: ax <pid> tree <windowTitle> [maxDepth] | press|focus <windowTitle> <path> | set <windowTitle> <path> <value> | setn <windowTitle> <path> <number> | pressd|focusd|setd <windowTitle> <role> <desc> [value]")
    exit(2)
}

let pid = pid_t(args[1])!
let app = appElement(pid)
let cmd = args[2]

if cmd == "trusted" {
    print(AXIsProcessTrusted())
    exit(0)
}

let keyMap: [String: CGKeyCode] = ["down": 125, "up": 126, "left": 123, "right": 124,
                                   "return": 36, "tab": 48, "space": 49, "escape": 53,
                                   "delete": 51, "home": 115, "end": 119]

if cmd == "key" {
    guard args.count > 3, let code = keyMap[args[3]] else { print("unknown key"); exit(2) }
    for down in [true, false] {
        CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down)?.postToPid(pid)
    }
    print("key \(args[3]) sent")
    exit(0)
}

if cmd == "mouse" {
    guard args.count > 4, let x = Double(args[3]), let y = Double(args[4]) else { exit(2) }
    let pt = CGPoint(x: x, y: y)
    for t in [CGEventType.leftMouseDown, CGEventType.leftMouseUp] {
        if let e = CGEvent(mouseEventSource: nil, mouseType: t,
                           mouseCursorPosition: pt, mouseButton: .left) {
            e.postToPid(pid)
        }
    }
    print("mouse \(Int(x)),\(Int(y)) sent")
    exit(0)
}

if cmd == "type" {
    guard args.count > 3 else { exit(2) }
    let utf16 = Array(args[3].utf16)
    for down in [true, false] {
        if let ev = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down) {
            ev.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: utf16)
            ev.postToPid(pid)
        }
    }
    print("typed \(args[3].count) chars")
    exit(0)
}

guard let win = findWindow(app, args[3]) else {
    print("window not found: \(args[3])")
    exit(3)
}

switch cmd {
case "tree":
    let depth = args.count > 4 ? Int(args[4])! : 6
    walk(win, 0, "", depth)
case "act":
    guard let el = resolve(win, args[4]) else { print("no element"); exit(4) }
    let action = args.count > 5 ? args[5] : "AXPress"
    let err = AXUIElementPerformAction(el, action as CFString)
    print("action \(action) err=\(err.rawValue)")
case "frame":
    guard let el = resolve(win, args[4]) else { print("no element"); exit(4) }
    let p = pointAttr(el, kAXPositionAttribute) ?? .zero
    let s = sizeAttr(el, kAXSizeAttribute) ?? .zero
    print("x=\(Int(p.x)) y=\(Int(p.y)) w=\(Int(s.width)) h=\(Int(s.height)) cx=\(Int(p.x + s.width/2)) cy=\(Int(p.y + s.height/2))")
case "press":
    guard let el = resolve(win, args[4]) else { print("no element"); exit(4) }
    let err = AXUIElementPerformAction(el, kAXPressAction as CFString)
    print("press err=\(err.rawValue)")
case "focus":
    guard let el = resolve(win, args[4]) else { print("no element"); exit(4) }
    let err = AXUIElementSetAttributeValue(el, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    print("focus err=\(err.rawValue)")
case "set":
    guard let el = resolve(win, args[4]) else { print("no element"); exit(4) }
    let err = AXUIElementSetAttributeValue(el, kAXValueAttribute as CFString, args[5] as CFString)
    print("set err=\(err.rawValue)")
case "setn":
    guard let el = resolve(win, args[4]), let number = Double(args[5]) else { print("no element or number"); exit(4) }
    var value = number
    guard let cf = CFNumberCreate(nil, .doubleType, &value) else { print("no number"); exit(4) }
    let err = AXUIElementSetAttributeValue(el, kAXValueAttribute as CFString, cf)
    print("setn err=\(err.rawValue)")
case "pressd":
    guard let el = findByDesc(win, args[4], args[5]) else { print("no element"); exit(4) }
    print("press err=\(AXUIElementPerformAction(el, kAXPressAction as CFString).rawValue)")
case "focusd":
    guard let el = findByDesc(win, args[4], args[5]) else { print("no element"); exit(4) }
    print("focus err=\(AXUIElementSetAttributeValue(el, kAXFocusedAttribute as CFString, kCFBooleanTrue).rawValue)")
case "setd":
    guard args.count > 6, let el = findByDesc(win, args[4], args[5]) else { print("no element"); exit(4) }
    print("set err=\(AXUIElementSetAttributeValue(el, kAXValueAttribute as CFString, args[6] as CFString).rawValue)")
case "key":
    let map: [String: CGKeyCode] = ["down": 125, "up": 126, "left": 123, "right": 124,
                                    "return": 36, "tab": 48, "space": 49, "escape": 53,
                                    "delete": 51, "home": 115, "end": 119]
    guard let code = map[args[4]] else { print("unknown key"); exit(2) }
    for down in [true, false] {
        if let ev = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down) {
            ev.postToPid(pid)
        }
    }
    print("key \(args[4]) sent")
case "type":
    let text = args[4]
    let utf16 = Array(text.utf16)
    for down in [true, false] {
        if let ev = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down) {
            ev.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: utf16)
            ev.postToPid(pid)
        }
    }
    print("typed \(text.count) chars")
default:
    print("unknown command")
    exit(2)
}
