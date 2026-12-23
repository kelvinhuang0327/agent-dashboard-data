import AppKit
import ApplicationServices
import CryptoKit

// Reduce only the message list. Never return a transcript, a permission card or a draft.
struct MuseTurn {
    enum Role { case user, assistant, other }
    let role: Role
    let body: String

    static func rendered(styles: [String], leaves: [String], menus: Int) -> MuseTurn? {
        guard !leaves.isEmpty else { return nil }
        if styles.contains("hatch-chat-groupable-bubble") && leaves.first == "你：" {
            return MuseTurn(role: .user, body: leaves.dropFirst().joined())
        }
        if styles.contains("flex") && styles.contains("flex-col") && menus == 1 && leaves.count == 1 {
            return MuseTurn(role: .assistant, body: leaves[0])
        }
        return MuseTurn(role: .other, body: leaves.joined())
    }

    static func reply(_ turns: [MuseTurn], request: String, question: String) -> String {
        let hits = turns.filter { $0.body.contains(request) }
        guard hits.count == 2, hits[0].role == .user,
              hits[1].role == .assistant, hits[1].body.utf8.count <= 8192,
              hits[1].body.hasPrefix("{"), hits[1].body.hasSuffix("}") else { return "" }
        // A previously pasted test template ended with a smart closing quote.
        // Accept that exact rendered suffix only on read, never when submitting.
        let legacy = question.hasPrefix("儀表板 synthetic 隔離測試。")
            && question.hasSuffix("繁體中文簡短理由\"}")
            && hits[0].body.utf8.elementsEqual((String(question.dropLast(2)) + "”}").utf8)
        guard legacy || hits[0].body.utf8.elementsEqual(question.utf8) else { return "" }
        return hits[1].body
    }
}

struct MuseHeader {
    var linked = 0
    var avatars = 0
    var badges = 0

    static func selectedMain(_ label: String, styles: [String]) -> Bool {
        // The navigation row can append a compact elapsed time after an update.
        guard styles.contains("bg-fill-secondary-elevated/50") else { return false }
        return label == "主要聊天室" ||
            label.range(of: #"\A主要聊天室 [0-9]{1,4}[smhdw]\z"#, options: .regularExpression) != nil
    }

    var matches: Bool {
        // The compact layout hides the linked label, and shows the same
        // assistant name on both a circular avatar and its adjacent badge.
        (linked == 1 && avatars == 0 && badges == 0) ||
            (linked == 0 && avatars == 1 && badges == 1)
    }
}

extension ManagerAX {
    private func musePin(_ s: String) -> String {
        SHA256.hash(data: Data(s.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    // Older virtualized rows contain explicit role prefixes. Rendered rows use a
    // separate message group and a completed assistant paragraph with a menu.
    private func museTurn(_ row: Element) -> MuseTurn? {
        let role = str(row, "AXRole")
        if role == "AXStaticText" {
            let s = str(row, "AXValue")
            for (prefix, author) in [("用戶訊息：", MuseTurn.Role.user), ("助理訊息：", .assistant)] {
                if s.hasPrefix(prefix) { return MuseTurn(role: author, body: String(s.dropFirst(prefix.count))) }
            }
            return nil
        }
        guard role == "AXGroup" else { return nil }
        var leaves = [String](), menus = 0, budget = 160
        func visit(_ e: Element, _ depth: Int) {
            budget -= 1
            guard budget > 0, depth < 18 else { return }
            switch str(e, "AXRole") {
            case "AXStaticText":
                leaves.append(str(e, "AXValue"))
            case "AXGroup":
                for c in children(e) { visit(c, depth + 1) }
            case "AXPopUpButton":
                if str(e, "AXTitle") == "更多選項" { menus += 1 }
            default: break
            }
        }
        visit(row, 0)
        guard budget > 0 else { return nil }
        return MuseTurn.rendered(styles: get(row, "AXDOMClassList") as? [String] ?? [],
                                 leaves: leaves, menus: menus)
    }

    func museView(_ app: Element, includeMinimized: Bool, reading: Bool) -> (target: Target, turns: [MuseTurn])? {
        guard provider == "muse", let windows = get(app, "AXWindows") as? [Element] else { return nil }
        let main = windows.filter { str($0, "AXIdentifier") == "hatch-full" && str($0, "AXTitle") == "Muse" }
        guard main.count == 1, let window = main.first,
              includeMinimized || get(window, "AXMinimized") as? Bool != true else { return nil }
        var budget = 2500, pages = [Element](), inputs = [Element](), lists = [Element]()
        var header = MuseHeader(), selected = 0, busy = false, buttons = [Element]()
        func visit(_ e: Element, _ depth: Int, _ inPage: Bool) {
            budget -= 1
            guard budget > 0, depth < 42 else { return }
            let role = str(e, "AXRole")
            if role == "AXWebArea" {
                guard !inPage, matches(e) else { return }
                pages.append(e)
                for c in children(e) { visit(c, depth + 1, true) }
                return
            }
            if inPage {
                switch role {
                case "AXGroup":
                    if str(e, "AXDescription") == "聊天訊息" {
                        lists.append(e)
                        return
                    }
                case "AXStaticText":
                    if str(e, "AXValue") == "已連結", let p = get(e, "AXParent") {
                        let peers = children(p as! Element)
                        if peers.count == 2 && CFEqual(peers[1], e) && str(peers[0], "AXRole") == "AXStaticText"
                            && musePin(str(peers[0], "AXValue")) == message { header.linked += 1 }
                    }
                    return
                case "AXTextArea":
                    if str(e, "AXDescription") == "傳送訊息", get(e,"AXEnabled") as? Bool == true { inputs.append(e) }
                    return
                case "AXButton":
                    let label = str(e, "AXTitle")
                    if label == "傳送" { buttons.append(e) }
                    if label.utf8.count <= 320 && musePin(label) == message {
                        let styles = get(e, "AXDOMClassList") as? [String] ?? []
                        if styles.contains("aspect-square") && styles.contains("rounded-full") {
                            header.avatars += 1
                        } else if styles.contains("shadow-blur-elevation-01") && styles.contains("max-w-80") {
                            header.badges += 1
                        }
                    }
                    if label.hasPrefix("主要聊天室"),
                       MuseHeader.selectedMain(label, styles: get(e,"AXDOMClassList") as? [String] ?? []) {
                        selected += 1
                    }
                    let stop = ["停止","停止生成","停止回覆","停止產生","取消回覆","移除附件","移除檔案","移除圖片","取消編輯"]
                    if stop.contains(label) || stop.contains(str(e, "AXDescription")) { busy = true }
                    return
                case "AXSheet","AXDialog": busy = true; return
                case "AXImage","AXTextField","AXPopUpButton": return
                default: break
                }
            }
            for c in children(e) { visit(c, depth + 1, inPage) }
        }
        visit(window, 0, false)
        guard budget > 0, pages.count == 1, lists.count == 1, inputs.count == 1, selected == 1, header.matches,
              buttons.count <= 1, !busy, matches(pages[0]) else { return nil }
        let rows = children(lists[0])
        guard rows.count <= 1000 else { return nil }
        let turns = rows.compactMap(museTurn)
        if !reading {
            guard turns.contains(where: { $0.role == .assistant && musePin($0.body) == anchor }),
                  !turns.contains(where: { $0.body.contains(request) }) else { return nil }
        }
        return (Target(web: pages[0], field: inputs[0], button: buttons.first), turns)
    }

    // Polling never activates a window, follows links, pastes or sends a message.
    func museReply() -> String {
        guard provider == "muse", !text.isEmpty, AXIsProcessTrusted(), let id = Self.apps[provider] else { return "" }
        let apps = NSRunningApplication.runningApplications(withBundleIdentifier: id)
        guard apps.count == 1, let app = apps.first else { return "" }
        let a = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(a, 1)
        guard let view = museView(a, includeMinimized: true, reading: true) else { return "" }
        return MuseTurn.reply(view.turns, request: request, question: text)
    }
}
