import AppKit

// This process has no accessibility privileges. Only its own dialog accepts input.
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let menu = NSMenu()
let edit = NSMenu(title: "编辑")
let item = menu.addItem(withTitle: "编辑", action: nil, keyEquivalent: "")
item.submenu = edit
edit.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
edit.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
app.mainMenu = menu
let dialog = NSAlert()
dialog.messageText = "设置快速会议"
dialog.informativeText = "在腾讯会议中点头像，打开「个人会议室」，填写你自己的 10 位个人会议号。号码只保存在本机，以后点「快速会议」可直接使用。"
let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 30))
field.placeholderString = "个人会议号"
field.font = .monospacedDigitSystemFont(ofSize: 16, weight: .regular)
dialog.accessoryView = field
dialog.window.initialFirstResponder = field
dialog.addButton(withTitle: "保存并入会")
dialog.addButton(withTitle: "取消").keyEquivalent = "\u{1b}"
app.activate(ignoringOtherApps: true)
while dialog.runModal() == .alertFirstButtonReturn {
    let digits = field.stringValue.filter { !$0.isWhitespace && $0 != "-" }
    if digits.utf8.count == 10 && digits.utf8.allSatisfy({ (48...57).contains($0) }) {
        // The parent reads this private pipe. No number is sent on the command line.
        FileHandle.standardOutput.write(Data(digits.utf8))
        break
    }
    dialog.messageText = "请填写完整的 10 位个人会议号"
    field.selectText(nil)
}
