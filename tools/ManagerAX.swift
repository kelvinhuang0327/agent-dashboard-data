import AppKit
import ApplicationServices
import CryptoKit

// No global keyboard events. A single typed envelope is delivered by the Mac host.
struct ManagerAX {
    typealias Element = AXUIElement
    struct Target {
        let web: Element
        let field: Element
        let button: Element?
    }
    static let apps = ["codex":"com.openai.codex", "claude1":"com.anthropic.claudefordesktop",
                       "gemini":"com.google.antigravity", "dot":"com.google.Chrome", "muse":"com.meta.endo"]
    let provider: String
    let thread: String
    let text: String
    let request: String
    let anchor: String
    let message: String
    let resumeInput: Bool
    let until: Date

    private var skLink: String {
        "https://chatgpt.com/dots?id="+thread+"&message_id="+message
    }

    init?(_ row: [String:String]) {
        guard let provider = row["provider"], Self.apps[provider] != nil,
              let thread = row["thread"], let text = row["text"], text.utf8.count <= 20000,
              let key = row["request"], key.range(of: "^[0-9a-f]{32}$", options:.regularExpression) != nil,
              (text.contains("\"request\":\""+key+"\"") ||
               (provider=="muse" && text.isEmpty && CommandLine.arguments.contains("--verify")) ||
               (provider=="dot" && text.isEmpty && CommandLine.arguments.contains("--locate-sk"))),
              !text.contains("\n"),
              let end = row["until"], let date = ISO8601DateFormatter().date(from:end) else {return nil}
        self.provider=provider; self.thread=thread; self.text=text; request=key
        anchor=row["anchor"] ?? ""; until=date
        message=row["message"] ?? ""
        if provider=="muse" {
            guard thread=="main", message.range(of:"^[0-9a-f]{64}$",options:.regularExpression) != nil,
                  anchor.range(of:"^[0-9a-f]{64}$",options:.regularExpression) != nil else{return nil}
        }
        if provider=="dot" {
            let parts=thread.components(separatedBy:"~")
            guard parts.count==2, UUID(uuidString:parts[0])?.uuidString.lowercased()==parts[0],
                  parts[1].range(of:"^[0-9a-f]{32}$",options:.regularExpression) != nil,
                  message.range(of:"^Sentinel_[0-9a-f]{32}$",options:.regularExpression) != nil,
                  anchor.range(of:"^[0-9a-f]{64}$",options:.regularExpression) != nil else{return nil}
        }
        resumeInput=provider != "muse" && row["resume"]=="check-draft"
    }

    func get(_ e:Element,_ key:String) -> CFTypeRef? {
        var out: CFTypeRef?
        if AXUIElementCopyAttributeValue(e,key as CFString,&out) != .success {return nil}
        return out
    }
    func str(_ e:Element,_ key:String) -> String {
        let v=get(e,key)
        if let s=v as? String {return s}
        return (v as? URL)?.absoluteString ?? ""
    }
    func children(_ e:Element) -> [Element] {get(e,"AXChildren") as? [Element] ?? []}
    private func quiet() -> Bool {
        CGEventSource.secondsSinceLastEventType(.hidSystemState,eventType:.keyDown) > 1.5
    }
    private func submit(_ a:Element, _ app:NSRunningApplication, _ field:Element) -> Bool {
        let pid=app.processIdentifier
        guard app.isActive, NSWorkspace.shared.frontmostApplication?.processIdentifier==pid,
              let focus=get(a,"AXFocusedUIElement"), CFEqual(focus,field),
              Date()<until, quiet() else{return false}
        if provider != "gemini" && provider != "dot" {return DeskSubmitToApp(a,pid)}
        // Chrome and Antigravity use one process-targeted Return without IME modifiers.
        guard let down=CGEvent(keyboardEventSource:nil,virtualKey:36,keyDown:true),
              let up=CGEvent(keyboardEventSource:nil,virtualKey:36,keyDown:false) else{return false}
        down.flags=[]; up.flags=[]
        down.postToPid(pid)
        up.postToPid(pid)
        return true
    }
    private func blank(_ e:Element, send:Element?=nil) -> Bool {
        guard let v=get(e,"AXValue") as? String else{return false}
        if provider=="muse" {
            // A native empty textarea has an empty value and may expose a placeholder child.
            return v.isEmpty && str(e,"AXPlaceholderValue")=="傳送訊息"
        }
        if provider=="dot" {
            // Chrome exposes the empty composer's CSS hint as a static text child.
            // A real draft (including the same words) enables Send.
            guard let send=send, get(send,"AXEnabled") as? Bool == false else{return false}
            if v=="傳送訊息" || v=="傳送訊息\n" {
                var leaf=e
                for _ in 0..<2 {
                    let parts=children(leaf)
                    guard parts.count==1, str(parts[0],"AXRole")=="AXGroup",
                          str(parts[0],"AXValue").isEmpty else{return false}
                    leaf=parts[0]
                }
                let leaves=children(leaf)
                return leaves.count==1 && str(leaves[0],"AXRole")=="AXStaticText"
                    && str(leaves[0],"AXValue")=="傳送訊息" && children(leaves[0]).isEmpty
            }
        }
        guard v.isEmpty || v=="\n" else{return false}
        return children(e).allSatisfy { c in
            let role=str(c,"AXRole")
            let value=str(c,"AXValue")
            return ["AXStaticText","AXGroup"].contains(role) && (value.isEmpty || value=="\n")
                && children(c).allSatisfy{str($0,"AXValue").trimmingCharacters(in:.newlines).isEmpty}
        }
    }
    private func filled(_ e:Element) -> Bool {
        guard let value=get(e,"AXValue") as? String else{return false}
        if provider != "gemini" {
            return value.utf8.elementsEqual(text.utf8) || value.utf8.elementsEqual((text+"\n").utf8)
        }
        // Antigravity can keep AXValue at a single line break after Paste.
        // Accept only one plain text leaf matching the entire envelope.
        guard ["","\n",text,text+"\n",text+"\u{200B}"].contains(value),
              children(e).count==1, let group=children(e).first, str(group,"AXRole")=="AXGroup",
              children(group).count==1,let leaf=children(group).first,
              str(leaf,"AXRole")=="AXStaticText" else{return false}
        return str(leaf,"AXValue").utf8.elementsEqual(text.utf8)
    }
    func matches(_ web:Element) -> Bool {
        if provider=="muse" {
            return str(web,"AXURL")=="https://muse.ai/" && str(web,"AXDescription")=="Hatch"
        }
        if provider=="dot" {
            let url=str(web,"AXURL")
            return str(web,"AXTitle")=="SK" && (url=="https://chatgpt.com/dots/"+thread || url==skLink)
        }
        guard str(web,"AXTitle").hasPrefix("總管") else{return false}
        let url=str(web,"AXURL")
        switch provider {
        case "claude1": return url=="https://claude.ai/epitaxy/"+thread
        case "gemini":
            guard let u=URLComponents(string:url) else{return false}
            return u.scheme=="http" && u.host=="127.0.0.1" && u.path=="/c/"+thread
        case "codex": return url=="app://-/index.html" && anchor.count==32
        default:return false
        }
    }

    private func target(_ a:Element, includeMinimized:Bool=false, seenSK:()->Void = {},
                        unavailable:()->Void = {}) -> Target? {
        if provider=="muse" {
            return museView(a,includeMinimized:includeMinimized,reading:false)?.target
        }
        guard let windows=get(a,"AXWindows") as? [Element] else{return nil}
        var hits=[Target]()
        var skCount=0
        var budget=14000
        func visit(_ e:Element,_ depth:Int,_ inWeb:Bool,_ body:(Element,String)->Void) {
            budget-=1
            guard budget>0, depth<60 else{return}
            let role=str(e,"AXRole")
            if role=="AXWebArea" && inWeb {return}
            body(e,role)
            if ["AXStaticText","AXTextArea","AXButton","AXImage","AXWebArea"].contains(role){return}
            for child in children(e) { visit(child,depth+1,inWeb,body) }
        }
        // Antigravity nests the actual conversation under a data: shell.
        func scan(_ e:Element,_ depth:Int) {
            budget-=1
            guard budget>0,depth<40 else{return}
            let role=str(e,"AXRole")
            if provider=="dot" && role=="AXWebArea" {
                let url=str(e,"AXURL")
                if url==skLink && !matches(e) {
                    seenSK()
                    for child in children(e) {
                        visit(child,0,true) { node,r in
                            if r=="AXStaticText" {
                                let t=str(node,"AXValue")
                                if t.contains("Plus") && t.lowercased().contains("dot") {unavailable()}
                            }
                        }
                    }
                    return
                }
                guard matches(e) else{return}
                seenSK()
                skCount+=1
            }
            if role=="AXWebArea" && matches(e) {
                var inputs=[Element](), buttons=[Element]()
                var proof=provider != "codex" && provider != "dot", blocked=false
                for child in children(e) {
                    visit(child,0,true) { node,r in
                        switch r {
                        case "AXStaticText":
                            if provider=="dot" {
                                let t=str(node,"AXValue")
                                if t.contains(request) || t.contains("SK 正在輸入") {blocked=true}
                                if t.contains("SK") && SHA256.hash(data:Data(t.utf8)).map({String(format:"%02x",$0)}).joined()==anchor {
                                    proof=true
                                }
                            }
                            if provider=="codex" {
                                let t=str(node,"AXValue")
                                if t.contains(anchor), let data=t.data(using:.utf8),
                                   let obj=try? JSONSerialization.jsonObject(with:data) as? [String:String],
                                   obj["request"]==anchor, obj["reason"] != nil, obj["choice"] != nil,
                                   !t.contains("<ID>"), !t.contains("<理由>") { proof=true }
                            }
                        case "AXTextArea":
                            let label=str(node,"AXDescription")
                            let labels=["codex":["與 Codex 協作","Work with Codex","Ask Codex"],
                                        "claude1":["Prompt"], "gemini":["Message input"], "dot":["訊息","Message"]]
                            if labels[provider]?.contains(label)==true {inputs.append(node)}
                        case "AXButton":
                            let labels=[str(node,"AXTitle"),str(node,"AXDescription")]
                            if labels.contains(where:{["Stop generation","Stop response","停止產生","停止回覆","停止生成","停止","Stop","Cancel (⌃C)"].contains($0)}) {blocked=true}
                            if provider=="dot" && labels.contains(where:{["移除附件","移除檔案","取消回覆","Remove attachment","Remove file","Cancel reply"].contains($0)}) {blocked=true}
                            let accepted=["claude1":["Send"],"codex":["傳送","Send","Send message"],"gemini":["Send message"],
                                          "dot":["傳送","Send","Send message"]]
                            if labels.contains(where:{accepted[provider]?.contains($0)==true}) &&
                                (provider=="dot" || get(node,"AXEnabled") as? Bool==true) {buttons.append(node)}
                        default:break
                        }
                    }
                }
                if proof && !blocked && inputs.count==1 && buttons.count<=1 {
                    hits.append(Target(web:e,field:inputs[0],button:buttons.first))
                }
                return
            }
            if ["AXStaticText","AXTextArea","AXButton","AXImage"].contains(role){return}
            for child in children(e) {scan(child,depth+1)}
        }
        for window in windows where includeMinimized || get(window,"AXMinimized") as? Bool != true {scan(window,0)}
        return budget>0 && skCount<=1 && hits.count==1 ? hits[0] : nil
    }

    private func paste(_ app:NSRunningApplication,_ a:Element,_ t:Target) -> Bool {
        guard let bar=get(a,"AXMenuBar") else{return false}
        let menus=children(bar as! Element).filter{["Edit","編輯"].contains(str($0,"AXTitle"))}
        let actions=menus.flatMap(children).flatMap(children).filter{["Paste","貼上"].contains(str($0,"AXTitle"))}
        guard actions.count==1 else{return false}
        let e=t.field
        guard app.isActive, AXUIElementSetAttributeValue(e,"AXFocused" as CFString,kCFBooleanTrue) == .success
        else{return false}
        Thread.sleep(forTimeInterval:0.15)
        func safe() -> Bool {
            guard quiet(), app.isActive, Date()<until, matches(t.web), blank(e,send:t.button),
                  let focus=get(a,"AXFocusedUIElement"), CFEqual(e,focus),
                  get(e,"AXFocused") as? Bool==true else{return false}
            return true
        }
        guard safe() else{return false}
        let pb=NSPasteboard.general
        let initial=pb.changeCount
        var saved=[NSPasteboardItem]()
        for old in pb.pasteboardItems ?? [] {
            let copy=NSPasteboardItem()
            for type in old.types {
                guard let data=old.data(forType:type),copy.setData(data,forType:type) else{return false}
            }
            saved.append(copy)
        }
        let temp=NSPasteboardItem()
        temp.setString(text,forType:.string)
        temp.setData(Data(),forType:NSPasteboard.PasteboardType("org.nspasteboard.TransientType"))
        guard safe(), pb.changeCount==initial else{return false}
        pb.clearContents()
        let wrote=pb.writeObjects([temp])
        let stamp=pb.changeCount
        defer {
            if pb.changeCount==stamp {
                pb.clearContents()
                if !saved.isEmpty {_=pb.writeObjects(saved)}
            }
        }
        if provider=="muse" {
            guard let current=target(a), CFEqual(current.field,e), CFEqual(current.web,t.web) else{return false}
        }
        guard wrote,safe(),pb.changeCount==stamp,
              AXUIElementPerformAction(actions[0],"AXPress" as CFString) == .success else{return false}
        Thread.sleep(forTimeInterval:0.4)
        return true
    }
    private func front(_ app:NSRunningApplication,_ a:Element)->Bool {
        if app.isActive && NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier {return true}
        _=AXUIElementSetAttributeValue(a,"AXFrontmost" as CFString,kCFBooleanTrue)
        app.activate(options:[])
        for i in 0..<20 {
            if app.isActive && NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier {return true}
            if i==6,let url=app.bundleURL {
                let c=NSWorkspace.OpenConfiguration()
                c.activates=true
                NSWorkspace.shared.openApplication(at:url,configuration:c)
            }
            Thread.sleep(forTimeInterval:0.1)
        }
        return false
    }
    // A long conversation may have scrolled the last receipt out of the AX tree.
    private func scrollToLatest(_ a:Element,_ app:NSRunningApplication) {
        guard provider=="codex",quiet(),app.isActive,
              let windows=get(a,"AXWindows") as? [Element] else{return}
        let labels=["捲動至底部","Scroll to bottom"]
        var buttons=[Element]()
        var busy=false
        func find(_ e:Element,_ depth:Int,_ inside:Bool) {
            guard depth<50 else{return}
            let role=str(e,"AXRole")
            if role=="AXTextArea" && !blank(e) {busy=true}
            if role=="AXButton" && inside {
                if labels.contains(str(e,"AXTitle")) {buttons.append(e)}
                if ["停止","Stop"].contains(str(e,"AXTitle")) {busy=true}
            }
            if ["AXButton","AXImage","AXStaticText","AXTextArea"].contains(role){return}
            for child in children(e) {find(child,depth+1,role=="AXWebArea" ? matches(e) : inside)}
        }
        for w in windows {find(w,0,false)}
        guard !busy,buttons.count==1,let button=buttons.first,quiet(),app.isActive,
              AXUIElementSetAttributeValue(button,"AXFocused" as CFString,kCFBooleanTrue) == .success else{return}
        Thread.sleep(forTimeInterval:0.2)
        if app.isActive,let e=get(a,"AXFocusedUIElement"),CFEqual(button,e),
           labels.contains(str(button,"AXTitle")),get(button,"AXFocused") as? Bool==true,quiet() {
            _=DeskSubmitToApp(a,app.processIdentifier)
            Thread.sleep(forTimeInterval:1.7)
        }
    }

    // The deep link selects a conversation, it never includes the question.
    // A matching prior receipt in the visible thread is still required afterwards.
    private func selectCodex(_ app:NSRunningApplication,_ a:Element)->Target? {
        guard provider=="codex",UUID(uuidString:thread)?.uuidString.lowercased()==thread,
              let bundle=app.bundleURL,let link=URL(string:"codex://threads/"+thread) else{return nil}
        var free=false, draft=false, budget=8000
        func inspect(_ node:Element,_ depth:Int) {
            budget-=1
            if depth>55 || budget<=0{return}
            let role=str(node,"AXRole")
            if role=="AXTextArea" {
                if blank(node) {free=true} else {draft=true}
                return
            }
            if ["AXStaticText","AXButton","AXImage"].contains(role){return}
            for child in children(node){inspect(child,depth+1)}
        }
        for w in get(a,"AXWindows") as? [Element] ?? [] {inspect(w,0)}
        guard free && !draft && budget>0 && Date()<until && quiet() else{return nil}
        let c=NSWorkspace.OpenConfiguration()
        c.activates=false
        NSWorkspace.shared.open([link],withApplicationAt:bundle,configuration:c)
        for i in 0..<5 {
            Thread.sleep(forTimeInterval:0.4)
            if let t=target(a){return t}
            if i==1 && quiet() && front(app,a) {scrollToLatest(a,app)}
        }
        return nil
    }

    // Open only the user-paired message. Never put a question in a URL or a search box.
    private func openSK(_ id:String) -> Bool {
        guard provider=="dot", quiet(), Date()<until,
              let bundle=NSWorkspace.shared.urlForApplication(withBundleIdentifier:id),
              let link=URL(string:skLink) else{return false}
        let c=NSWorkspace.OpenConfiguration()
        c.activates=true
        NSWorkspace.shared.open([link],withApplicationAt:bundle,configuration:c)
        return true
    }

    func deliver(checkOnly:Bool=false,locate:Bool=false) -> String {
        guard AXIsProcessTrusted() else{return "permission"}
        guard Date()<until else{return "stale"}
        guard let id=Self.apps[provider] else{return "identity"}
        let previous=NSWorkspace.shared.frontmostApplication
        var apps=NSRunningApplication.runningApplications(withBundleIdentifier:id)
        var opened=false
        if provider=="dot" && (!checkOnly || locate) && apps.isEmpty {
            opened=openSK(id)
            for _ in 0..<40 where opened && apps.isEmpty {
                Thread.sleep(forTimeInterval:0.25)
                apps=NSRunningApplication.runningApplications(withBundleIdentifier:id)
            }
        }
        guard apps.count==1, let app=apps.first else{return "not-open"}
        let a=AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(a,2)
        defer {
            if (!checkOnly || locate),app.isActive,let p=previous,p != app {_=p.activate(options:[])}
        }
        var seen=false, denied=false
        var firstMatch=target(a,includeMinimized:true,seenSK:{seen=true},unavailable:{denied=true})
        if provider=="dot" && denied && firstMatch==nil {return "dot-access"}
        if provider=="dot" && (!checkOnly || locate) && firstMatch==nil {
            if !opened && !seen && !openSK(id) {return "not-open"}
            let deadline=Date().addingTimeInterval(20)
            while firstMatch==nil && Date()<deadline && Date()<until {
                Thread.sleep(forTimeInterval:0.55)
                firstMatch=target(a,includeMinimized:true,unavailable:{denied=true})
                if denied {return "dot-access"}
            }
        }
        guard let first=firstMatch ?? (checkOnly ? nil : selectCodex(app,a)),matches(first.web) else{return "target"}
        let existing = resumeInput && filled(first.field)
        guard existing || (blank(first.field,send:first.button) &&
            (first.button==nil || provider=="codex" || provider=="dot")) else{return "draft"}
        if checkOnly {return "verified"}
        guard quiet(),let win=get(first.field,"AXWindow") else{return "busy-window"}
        let window=win as! Element
        let minimized=get(window,"AXMinimized") as? Bool==true
        defer {
            if minimized && matches(first.web) && quiet() {
                _=AXUIElementSetAttributeValue(window,"AXMinimized" as CFString,kCFBooleanTrue)
            }
        }
        guard Date()<until else{return "stale"}
        if minimized {
            guard AXUIElementSetAttributeValue(window,"AXMinimized" as CFString,kCFBooleanFalse) == .success else{return "busy-window"}
            Thread.sleep(forTimeInterval:0.5)
        }
        guard front(app,a),quiet(),matches(first.web),Date()<until else{return "busy-window"}
        if provider=="dot" || provider=="muse" {
            if let frontWindow=get(a,"AXFocusedWindow"), !CFEqual(frontWindow,window) {
                guard AXUIElementPerformAction(window,"AXRaise" as CFString) == .success else{return "busy-window"}
            }
            Thread.sleep(forTimeInterval:0.25)
            guard let activeWindow=get(a,"AXFocusedWindow"), CFEqual(activeWindow,window),
                  quiet(), app.isActive, matches(first.web) else{return "busy-window"}
        }
        if existing {
            guard filled(first.field) else{return "check-draft"}
        } else if provider=="gemini" || provider=="dot" || provider=="muse" {
            guard paste(app,a,first) else{return "input"}
        } else {
            guard blank(first.field),matches(first.web),
                  AXUIElementSetAttributeValue(first.field,"AXValue" as CFString,text as CFString) == .success
            else{return "input"}
        }
        for _ in 0..<15 {
            if filled(first.field) {break}
            Thread.sleep(forTimeInterval:0.1)
        }
        _=AXUIElementSetAttributeValue(first.field,"AXFocused" as CFString,kCFBooleanTrue)
        Thread.sleep(forTimeInterval:0.3)
        guard let ready=target(a), CFEqual(first.web,ready.web), CFEqual(first.field,ready.field),
              let send=ready.button, get(send,"AXEnabled") as? Bool==true,
              matches(ready.web), filled(ready.field), app.isActive,
              let focus=get(a,"AXFocusedUIElement"), CFEqual(focus,ready.field),
              get(ready.field,"AXFocused") as? Bool==true,Date()<until else{return "check-draft"}
        guard matches(ready.web),filled(ready.field),quiet(),app.isActive else{return "check-draft"}
        // AXPress can report success without submitting a Chromium composer.
        // Never try a second input method after a submit attempt.
        if provider=="muse" {
            guard str(send,"AXTitle")=="傳送", Date()<until,
                  AXUIElementPerformAction(send,"AXPress" as CFString) == .success else{return "unknown"}
        } else {
            guard submit(a,app,ready.field) else{return "unknown"}
        }
        for _ in 0..<25 {
            Thread.sleep(forTimeInterval:0.15)
            if matches(ready.web), blank(ready.field,send:send) {return "submitted"}
        }
        return "unknown"
    }
}
