import AppKit
import ApplicationServices

// One process, no server. Input is private stdin, never argv. No settings changes.
@main struct DeskSender {
    static func main() {
        if CommandLine.arguments.count == 2 && CommandLine.arguments[1]=="--check" {
            print(AXIsProcessTrusted() ? "allowed" : "permission")
            return
        }
        let data=FileHandle.standardInput.readDataToEndOfFile()
        guard data.count<100000,let rows=try? JSONDecoder().decode([[String:String]].self,from:data),
              !rows.isEmpty,rows.count<=3,Set(rows.compactMap{$0["provider"]}).count==rows.count,
              Set(rows.compactMap{$0["request"]}).count==rows.count else {exit(2)}
        let locate=CommandLine.arguments.count==2 && CommandLine.arguments[1]=="--locate-sk"
        if rows.contains(where:{$0["provider"]=="dot" || $0["provider"]=="muse"}) && rows.count != 1 {exit(2)}
        if locate && (rows.first?["provider"] != "dot" || rows.first?["text"] != "") {exit(2)}
        let readMuse=CommandLine.arguments.count==2 && CommandLine.arguments[1]=="--read-muse"
        if readMuse && (rows.first?["provider"] != "muse" || rows.first?["text"]?.isEmpty != false) {exit(2)}
        let dry=locate || (CommandLine.arguments.count==2 && CommandLine.arguments[1]=="--verify")
        guard dry || readMuse || CommandLine.arguments.count==1 else{exit(2)}
        DispatchQueue.global(qos:.userInitiated).async {
            var results=[String:String]()
            for row in rows {
                guard let key=row["request"] else {exit(2)}
                if readMuse {
                    results[key]=ManagerAX(row)?.museReply() ?? ""
                } else {
                    results[key]=ManagerAX(row)?.deliver(checkOnly:dry,locate:locate) ?? "identity"
                }
            }
            guard let out=try? JSONEncoder().encode(results) else {exit(2)}
            FileHandle.standardOutput.write(out)
            exit(0)
        }
        RunLoop.main.run(until:Date().addingTimeInterval(80))
        exit(3)
    }
}
