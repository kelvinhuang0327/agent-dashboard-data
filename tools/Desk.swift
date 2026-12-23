import AppKit
import WebKit
import ApplicationServices

// No socket, URL scheme or remote content. Access follows the local macOS login session.
@main final class DeskApp: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate {
    private var window: NSWindow!
    private var browser: WKWebView?
    private var busy = false
    private var pendingRead = false
    private var activeTrial = ""
    private var monitor: Timer?
    private let config = Bundle.main.infoDictionary!

    func applicationDidFinishLaunching(_ notification: Notification) {
        activeTrial = config["DeskTrial"] as? String ?? ""
        let menu = NSMenu()
        for (title, items) in [("裁定中心", [("結束", "terminate:", "q")]),
                                ("編輯", [("剪下", "cut:", "x"), ("複製", "copy:", "c"),
                                        ("貼上", "paste:", "v"), ("全選", "selectAll:", "a")])] {
            let item = NSMenuItem()
            menu.addItem(item)
            let list = NSMenu(title: title)
            item.submenu = list
            for (name, action, key) in items {
                list.addItem(withTitle: name, action: Selector(action), keyEquivalent: key)
            }
        }
        NSApp.mainMenu = menu
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 800),
                          styleMask: [.titled,.closable,.miniaturizable,.resizable],
                          backing: .buffered, defer: false)
        window.title = config["DeskPreviewHome"] != nil ? "任務與裁定  ·  隔離預覽" :
                       config["DeskTrial"] == nil ? "任務與裁定  ·  本機私人操作區" : "總管試送  ·  SYNTHETIC"
        window.minSize = NSSize(width: 680, height: 500)
        window.isReleasedWhenClosed = false
        window.center()
        loadDesk()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        monitor = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in
            guard let self, !self.busy, !self.window.occlusionState.contains(.visible) else {return}
            self.refresh(["op":"read"])
        }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    private func loadDesk() {
        self.call(["op":"template"]) { response in
            guard response.hasPrefix("<!doctype html>") else { self.failure(); return }
            let c = WKWebViewConfiguration()
            c.websiteDataStore = .nonPersistent()
            c.userContentController.add(self, name: "desk")
            let view = WKWebView(frame: self.window.contentView!.bounds, configuration: c)
            view.navigationDelegate = self
            self.browser = view
            self.window.contentView = view
            view.loadHTMLString(response, baseURL: nil)
        }
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.request.url?.absoluteString == "about:blank" && action.navigationType == .other
                        ? .allow : .cancel)
    }
    private func failure() {
        let alert = NSAlert()
        alert.messageText = "無法讀取看板，請確認本機程式和資料來源。"
        alert.runModal()
        NSApp.terminate(nil)
    }

    private func call(_ msg: [String: Any], done: @escaping (String) -> Void) {
        guard let executable = config["DeskPython"] as? String, let root = config["DeskRoot"] as? String,
              let data = try? JSONSerialization.data(withJSONObject: msg), data.count <= 8192 else {
            notify(["error":"資料太長或啟動設定不完整。"]); return
        }
        let trial = activeTrial
        let register = trial.isEmpty ? (config["DeskRegister"] as? String ?? "") : ""
        busy = true
        DispatchQueue.global().async {
            let proc = Process(), input = Pipe(), output = Pipe()
            proc.executableURL = URL(fileURLWithPath: executable)
            proc.arguments = ["-IB", "-c", "import sys; sys.path.insert(0,sys.argv[1]); from tools.desk_session import run; run(sys.argv[2],sys.argv[3],True)", root, register, trial]
            if let preview = self.config["DeskPreviewHome"] as? String {
                var environment = ProcessInfo.processInfo.environment
                environment["AGENT_DASHBOARD_PREVIEW_HOME"] = preview
                proc.environment = environment
            }
            if let buildID = self.config["DeskBuildID"] as? String {
                var environment = proc.environment ?? ProcessInfo.processInfo.environment
                environment["DASHBOARD_BUILD_ID"] = buildID
                proc.environment = environment
            }
            proc.standardInput = input
            proc.standardOutput = output
            proc.standardError = FileHandle.nullDevice
            var result = ""
            do {
                try proc.run()
                try input.fileHandleForWriting.write(contentsOf: data)
                try input.fileHandleForWriting.close()
                let raw = output.fileHandleForReading.readDataToEndOfFile()
                proc.waitUntilExit()
                if proc.terminationStatus == 0 { result = String(data:raw, encoding:.utf8) ?? "" }
            } catch { result = "" }
            let answer = result
            DispatchQueue.main.async {
                self.busy = false
                done(answer)
            }
        }
    }

    private func notify(_ payload: [String: Any]) {
        browser?.callAsyncJavaScript("window.deliver(packet)", arguments: ["packet": payload],
                                     in: nil, in: .page, completionHandler: nil)
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let view = browser, message.webView === view, message.frameInfo.isMainFrame,
              let msg = message.body as? [String: Any], let op = msg["op"] as? String else { return }
        if config["DeskPreviewHome"] != nil && !["read","codex_observe"].contains(op) { return }
        if config["DeskTrial"] != nil && op != "read" { return }
        if !activeTrial.isEmpty && !["read","return_home"].contains(op) {return}
        if op == "accessibility" {
            let opt = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
            _ = AXIsProcessTrustedWithOptions(opt)
            return
        }
        if op == "show" {
            let base = FileManager.default.homeDirectoryForCurrentUser
            NSWorkspace.shared.selectFile(base.appendingPathComponent("Library/Application Support/AgentDashboard/shared/snapshot.json").path, inFileViewerRootedAtPath: "")
            return
        }
        guard ["read","codex_observe","discover","pair","unpair","link","queue","dispatch","paste","agree","close",
               "start_trial","return_home"].contains(op) else { return }
        if busy {
            if op == "read" {
                pendingRead = true
            } else {
                notify(["error":"正在更新，請稍後再試。"])
            }
            return
        }
        if op == "return_home" {
            activeTrial = ""
            window.title = "任務與裁定  ·  本機私人操作區"
            refresh(["op":"read"])
            return
        }
        if (op == "start_trial" || (op == "dispatch" && msg["provider"] as? String != "claude2"))
            && !AXIsProcessTrusted() {
            notify(["error":"此程式尚未取得輔助使用權限，沒有送出。請到總管設定檢查。"])
            return
        }
        refresh(msg)
    }
    private func refresh(_ msg:[String:Any]) {
        call(msg) { result in
            guard var obj = try? JSONSerialization.jsonObject(with: Data(result.utf8)) as? [String: Any]
                else { self.failure(); return }
            let repeatRead = self.pendingRead
            self.pendingRead = false
            if let folder=obj.removeValue(forKey:"_trial") as? String {
                self.activeTrial=folder
                self.window.title="總管試送  ·  SYNTHETIC"
            }
            obj["axTrusted"]=AXIsProcessTrusted()
            obj["preview"]=self.config["DeskPreviewHome"] != nil
            obj["canReturn"]=self.config["DeskTrial"] == nil && !self.activeTrial.isEmpty
            self.notify(obj)
            if repeatRead { self.refresh(["op":"read"]) }
        }
    }
    static func main() {
        let app = NSApplication.shared
        let delegate = DeskApp()
        app.setActivationPolicy(.regular)
        app.delegate = delegate
        withExtendedLifetime(delegate) {app.run()}
    }
}
