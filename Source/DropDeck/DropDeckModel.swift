// DropDeck for Boring Notch, December 2026. GPL-3.0.
import SwiftUI
import AppKit

struct PhoneOption: Identifiable {
    let id: String
    let name: String
    let link: String
    var label: String { "\(name)  ·  \(link)  ·  \(id.suffix(6).uppercased())" }
}

@MainActor
final class DropDeckModel: ObservableObject {
    static let shared = DropDeckModel()
    let signer = DDSigner()
    @Published var devices = [PhoneOption]()
    @Published var device = UserDefaults.standard.string(forKey: "destination") ?? ""
    @Published var scanning = false
    @Published var saving = false
    @Published var settingsMessage = ""
    @Published var scanMessage = ""
    @Published private(set) var file: URL?
    @Published var icon: NSImage?
    @Published var name = ""
    @Published var bundle = ""
    @Published var status = ""
    @Published var inspecting = false
    @Published var installing = false
    @Published var percent: Int?
    @Published var success: Bool?
    @Published var showActivity = false
    @Published var requestedTab: String?
    private var generation = UUID()
    private var dismiss: Task<Void,Never>?
    @Published var exporting = false
    @Published var transferring = false
    var busy: Bool { saving || installing || exporting || transferring }
    var phone: PhoneOption? { devices.first { $0.id == device } }
    var saved: [String:Any]? {
        guard !device.isEmpty else { return nil }
        return UserDefaults.standard.dictionary(forKey: "identity." + device)
    }
    var expires: Date? {
        guard let stamp = saved?["expires"] as? Double else { return nil }
        return Date(timeIntervalSince1970: stamp)
    }
    var isExample: Bool { file.map(PreviewShelf.isExample) ?? false }
    var ready: Bool {
        file != nil && !busy && !scanning && !inspecting && !bundle.isEmpty && !isExample &&
            phone != nil && (expires ?? .distantPast) > Date() && success != true
    }
    var destination: String {
        if let phone { return phone.name + "  ·  " + phone.link }
        if let name = saved?["name"] as? String { return name + "  ·  Offline" }
        return scanning ? "Finding iPhone…" : "No iPhone selected"
    }
    func select(_ id: String) {
        guard !busy else { return }
        device = id
        settingsMessage = ""
        UserDefaults.standard.set(id,forKey:"destination")
        if let phone { UserDefaults.standard.set(phone.name, forKey:"phone." + id) }
    }
    func scan() {
        guard !scanning, !busy else { return }
        scanning = true
        scanMessage = ""
        signer.run(["action":"devices"]) { [weak self] result in
            guard let self else { return }
            scanning = false
            devices = (result["devices"] as? [[String:String]] ?? []).compactMap {
                guard let id = $0["id"], let name = $0["name"], let link = $0["link"] else { return nil }
                return PhoneOption(id:id, name:name,link:link)
            }
            if device.isEmpty && devices.count == 1 { select(devices[0].id) }
            if devices.isEmpty { scanMessage = result["text"] as? String ?? "Connect by USB and trust this Mac, or use Finder Wi-Fi sync." }
        }
    }
    func signingSettings() {
        requestedTab = "IPA Signing"
        SettingsWindowController.shared.showWindow()
    }
    func save(_ cert: URL, _ profile: URL, password: String, completion: @escaping () -> Void) {
        guard !busy, !scanning, phone != nil else { return }
        saving = true
        settingsMessage = "Checking certificate and device…"
        signer.validate(cert, profile: profile, password: password, device: device) { [weak self] result in
            guard let self else { return }
            saving = false
            if result["event"] as? String == "done" {
                settingsMessage = "Identity saved. Password stored in Keychain."
                completion()
            } else { settingsMessage = result["text"] as? String ?? "Could not save this identity." }
        }
    }
    func forget() {
        guard !busy else { return }
        signer.forget(device)
        settingsMessage = "Removed the preview’s saved signing identity."
    }
    func choose() {
        guard !busy else { return }
        let picker = NSOpenPanel()
        picker.allowedFileTypes = ["ipa"]
        picker.allowsMultipleSelection = false
        picker.canChooseDirectories = false
        picker.prompt = "Review IPA"
        NSApp.activate(ignoringOtherApps: true)
        if picker.runModal() == .OK, let url = picker.url {
            if let b = try? Bookmark(url:url) {
                ShelfStateViewModel.shared.add([ShelfItem(kind:.file(bookmark:b.data))])
            }
            review(url)
        }
    }
    func back() {
        guard !installing else { return }
        generation = UUID()
        dismiss?.cancel()
        showActivity = false
        file = nil
        inspecting = false
    }
    func review(_ url: URL) {
        guard !busy, url.isFileURL, url.pathExtension.lowercased() == "ipa" else { return }
        back()
        let token = generation
        file = url
        name = url.deletingPathExtension().lastPathComponent
        icon = nil
        percent = nil
        bundle = ""
        success = nil
        inspecting = true
        status = "Checking package…"
        PreviewShelf.present()
        if !isExample { scan() }
        signer.run(["action":"inspect", "ipa":url.path]) { [weak self] event in
            guard let self, generation == token else { return }
            if event["event"] as? String == "status" {
                if let preview = event["preview"] as? [String:Any] {
                    if let label = preview["name"] as? String, !label.isEmpty { name = label }
                    if let b64 = preview["icon"] as? String, let bytes = Data(base64Encoded:b64) {
                        icon = NSImage(data:bytes)
                    }
                }
                return
            }
            inspecting = false
            bundle = event["bundle"] as? String ?? ""
            status = bundle.isEmpty ? (event["text"] as? String ?? "Invalid IPA") : ""
        }
    }
    func install() {
        guard let file, ready else { return }
        installing = true
        success = nil
        status = "Checking identity…"
        percent = nil
        showActivity = true
        signer.install(file, device:device, bundle:bundle) { [weak self] event in
            guard let self else { return }
            if event["event"] as? String == "status" {
                status = event["text"] as? String ?? "Working…"
                percent = event["percent"] as? Int
                return
            }
            installing = false
            let ok = event["event"] as? String == "done" && event["bundle"] as? String == bundle
            success = ok
            percent = ok ? 100 : nil
            status = ok ? "Installed on " + destination : (event["text"] as? String ?? "No installation confirmation.")
            dismiss = Task { [weak self] in
                try? await Task.sleep(for:.seconds(4))
                if !Task.isCancelled { self?.showActivity = false }
            }
        }
    }
}
