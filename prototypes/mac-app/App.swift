// PROTOTYPE, throwaway. The barest shell: starts the bundled Python Daemon and shows what it prints.
// It asks for a permission itself only when the Daemon prints @ask-...
import AppKit

final class App: NSObject, NSApplicationDelegate {
    let text = NSTextView(frame: NSRect(x: 0, y: 0, width: 760, height: 440))
    var window: NSWindow!
    var daemon: Process?
    var quitting = false

    func applicationDidFinishLaunching(_ n: Notification) {
        let version = Bundle.main.infoDictionary!["CFBundleShortVersionString"] as! String
        window = NSWindow(contentRect: text.frame, styleMask: [.titled, .closable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "vox PROTOTYPE, build \(version)"
        window.isReleasedWhenClosed = false
        text.isEditable = false
        text.autoresizingMask = [.width]
        text.font = .monospacedSystemFont(ofSize: 13, weight: .regular)
        let scroll = NSScrollView(frame: text.frame)
        scroll.hasVerticalScroller = true
        scroll.documentView = text
        window.contentView = scroll
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        start()
    }

    func say(_ s: String) {
        text.textStorage?.append(NSAttributedString(
            string: s, attributes: [.font: text.font!, .foregroundColor: NSColor.textColor]))
        text.scrollToEndOfDocument(nil)
    }

    func start() {
        let res = Bundle.main.resourceURL!
        let p = Process(), out = Pipe()
        p.executableURL = res.appendingPathComponent("python/bin/python3.12")
        // -I: ignore the person's own Python setup. -B: never write into the signed bundle.
        p.arguments = ["-I", "-B", "-u", res.appendingPathComponent("daemon.py").path]
        p.standardOutput = out
        p.standardError = out
        p.standardInput = FileHandle.nullDevice
        out.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            let s = String(decoding: d, as: UTF8.self)
            DispatchQueue.main.async {
                self.say(s)
                if s.contains("@ask-input-monitoring") { _ = CGRequestListenEventAccess() }
            }
        }
        p.terminationHandler = { p in
            DispatchQueue.main.async {
                if self.quitting { return }
                self.say("Daemon exited (\(p.terminationStatus))\n")
                if p.terminationStatus == 75 { self.start() }  // it asked for a restart
            }
        }
        do { try p.run(); daemon = p } catch { say("could not start the Daemon: \(error)\n") }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ a: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ n: Notification) { quitting = true; daemon?.terminate() }
}

let delegate = App()
let menu = NSMenu(), item = NSMenuItem(), sub = NSMenu()
sub.addItem(withTitle: "Quit vox", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
item.submenu = sub
menu.addItem(item)
NSApplication.shared.mainMenu = menu
NSApp.setActivationPolicy(.regular)
NSApp.delegate = delegate
NSApp.run()
