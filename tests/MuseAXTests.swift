// Synthetic rows only. No accessibility calls, real assistant or UI.
@main struct MuseAXTests {
    static func main() {
        let key = String(repeating: "d", count: 32)
        let question = "儀表板 synthetic 隔離測試。\(key) 繁體中文簡短理由\"}"
        let answer = "{\"request\":\"\(key)\",\"choice\":\"A\"}"
        let user = MuseTurn.rendered(styles: ["hatch-chat-groupable-bubble"],
                                     leaves: ["你：",question], menus: 0)!
        let assistant = MuseTurn.rendered(styles: ["flex","flex-col"], leaves: [answer], menus: 1)!
        let wrong = MuseTurn.rendered(styles: ["hatch-chat-groupable-bubble"],
                                      leaves: ["你：",answer], menus: 0)!
        let partial = MuseTurn.rendered(styles: ["flex","flex-col"], leaves: [answer], menus: 0)!
        let noise = MuseTurn(role: .assistant, body: "An unrelated update")
        let smart = MuseTurn(role: .user, body: String(question.dropLast(2)) + "”}")
        func read(_ turns: [MuseTurn], _ expected: String = "") {
            precondition(MuseTurn.reply(turns, request: key, question: question) == expected)
        }
        read([user,assistant], answer)
        read([user,noise,assistant], answer)
        read([smart,assistant], answer)
        read([user,wrong])
        read([user,partial])
        read([assistant,user])
        read([assistant])
        read([user,assistant,assistant])
        read([user,user,assistant])
        read([MuseTurn(role:.user, body: question + " "),assistant])
        read([user,MuseTurn(role:.assistant, body: answer+" trailing text")])
        read([user,MuseTurn(role:.assistant, body: "{\"request\":\"other\"}")])
        precondition(MuseTurn.reply([smart,assistant],request:key,question:"test \(key)") == "")
        precondition(MuseHeader(linked: 1).matches)
        precondition(MuseHeader(avatars: 1, badges: 1).matches)
        precondition(!MuseHeader(avatars: 1).matches)
        precondition(!MuseHeader(linked: 1, avatars: 1, badges: 1).matches)
        precondition(!MuseHeader(linked: 2).matches)
        let selected = ["bg-fill-secondary-elevated/50"]
        precondition(MuseHeader.selectedMain("主要聊天室", styles: selected))
        precondition(MuseHeader.selectedMain("主要聊天室 13m", styles: selected))
        precondition(MuseHeader.selectedMain("主要聊天室 2h", styles: selected))
        precondition(!MuseHeader.selectedMain("主要聊天室 13m", styles: []))
        precondition(!MuseHeader.selectedMain("副聊天室 13m", styles: selected))
        precondition(!MuseHeader.selectedMain("主要聊天室 13m 備用", styles: selected))
        precondition(!MuseHeader.selectedMain("主要聊天室 13m\n", styles: selected))
        print("25 Muse row and header checks passed")
    }
}
