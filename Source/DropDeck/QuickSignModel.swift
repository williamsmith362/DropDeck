// DropDeck Preview. December 19, 2026. GPL-3.0.
import SwiftUI
import AppKit
import UniformTypeIdentifiers

struct AppFields: Equatable {
    var name = ""
    var bundle = ""
    var version = ""
    var build = ""
    var icon: URL?

    func changes(from source: AppFields) -> [String:String] {
        var edited = [String:String]()
        for (key,value,original) in [("name",name,source.name),("bundle",bundle,source.bundle),
                                     ("version",version,source.version),("build",build,source.build)] {
            let text = value.trimmingCharacters(in:.whitespacesAndNewlines)
            if text != original { edited[key] = text }
        }
        if let icon { edited["icon"] = icon.path }
        return edited
    }

    func problem(from source: AppFields) -> String? {
        let fields = changes(from:source)
        if let id = fields["bundle"], id.count > 255 || id.range(of:#"^[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)+$"#,options:.regularExpression) == nil {
            return "Use a bundle ID like com.example.app."
        }
        if let text = fields["name"], text.isEmpty || text.count > 80 || text.contains("/") || text.contains("\\") {
            return "Enter a name up to 80 characters without slashes."
        }
        for field in ["version","build"] {
            if let text = fields[field], text.range(of:#"^[0-9]{1,9}(\.[0-9]{1,9}){0,2}$"#,options:.regularExpression) == nil {
                return "Use one to three numbers separated by dots for the \(field)."
            }
        }
        return nil
    }
}

/// Quick signing has its own draft. Dropping a file here never starts a phone transfer.
@MainActor
final class QuickSignModel: ObservableObject {
    static let shared = QuickSignModel()
    private let deck = DropDeckModel.shared
    @Published private(set) var certificate: URL?
    @Published private(set) var profile: URL?
    @Published private(set) var file: URL?
    @Published private(set) var bundle = ""
    @Published private(set) var icon: NSImage?
    @Published private(set) var checking = false
    @Published private(set) var error = ""
    @Published private(set) var status = ""
    @Published private(set) var output: URL?
    @Published private(set) var original = AppFields()
    @Published private(set) var edits = AppFields()
    @Published private(set) var minimumOS = ""
    @Published private(set) var extensions = 0
    @Published private(set) var bytes: Int64 = 0
    @Published private(set) var signedBytes: Int64 = 0
    @Published private(set) var details = [String:Any]()
    @Published private(set) var identity = [String:Any]()
    @Published private(set) var checkingPhone = false
    @Published private(set) var installedOn = ""
    @Published private(set) var progress: Int?
    @Published private(set) var destinationReceipt = ""
    @Published private(set) var detailError = ""
    private var imported: StagedCertificate?
    private var fingerprint = ""
    private var detailToken = UUID()
    private var profileToken = UUID()
    private var revision = UUID()

    var expiry: Date? {
        if let stamp = identity["expires"] as? Double { return Date(timeIntervalSince1970:stamp) }
        return savedLabel == nil ? nil : deck.expires
    }
    var eligible: Bool? { identity["eligible"] as? Bool }
    private func versionNumbers(_ text: String) -> [Int]? {
        let parts = text.components(separatedBy:".")
        let values = parts.compactMap { Int($0) }
        guard values.count == parts.count, (1...3).contains(values.count) else { return nil }
        return values + Array(repeating:0,count:3-values.count)
    }
    var eligibilityWarning: String? {
        if let date = expiry, date <= Date() { return "The certificate or profile has expired." }
        if let os = details["os"] as? String, let installed = versionNumbers(os), let required = versionNumbers(minimumOS), installed.lexicographicallyPrecedes(required) {
            return "This app needs iOS \(minimumOS) or later."
        }
        if deck.phone != nil && eligible == false { return "This profile doesn’t include this phone." }
        return nil
    }
    var scopeWarning: String? {
        guard !edits.bundle.isEmpty, let scope = identity["allowed"] as? String, !scope.isEmpty else { return nil }
        if scope.hasSuffix("*") ? edits.bundle.hasPrefix(scope.dropLast()) : scope == edits.bundle { return nil }
        return "Profile covers \(scope). iOS may reject this bundle ID."
    }
    var canInstall: Bool {
        guard output != nil, !fingerprint.isEmpty, !deck.busy, !deck.scanning, deck.phone != nil,
              installedOn != deck.device, eligible == true, eligibilityWarning == nil, expiry != nil else { return false }
        return true
    }
    var currentIcon: NSImage? {
        if let url = edits.icon, let image = NSImage(contentsOf:url) { return image }
        return icon
    }
    func apply(_ fields: AppFields) {
        guard !deck.busy, !checking, fields.problem(from:original) == nil else { return }
        guard edits != fields else { return }
        edits = fields
        edits.bundle = fields.bundle.trimmingCharacters(in:.whitespacesAndNewlines)
        edits.name = fields.name.trimmingCharacters(in:.whitespacesAndNewlines)
        edits.version = fields.version.trimmingCharacters(in:.whitespacesAndNewlines)
        edits.build = fields.build.trimmingCharacters(in:.whitespacesAndNewlines)
        invalidateExport()
        details.removeValue(forKey:"installed")
        details.removeValue(forKey:"installedVersion")
        refreshProfile()
    }

    func invalidateExport() {
        output = nil
        fingerprint = ""
        installedOn = ""
        destinationReceipt = ""
        status = ""
        progress = nil
        error = ""
        signedBytes = 0
    }

    func refreshProfile() {
        let token = UUID()
        profileToken = token
        let phone = deck.device
        var query: [String:Any] = ["action":"profileInfo","device":phone]
        if let output {
            query["ipa"] = output.path
        } else if let profile {
            query["provision"] = profile.path
        } else {
            identity = [:]
            return
        }
        identity.removeValue(forKey:"eligible")
        deck.signer.run(query) { [weak self] event in
            guard let self, profileToken == token, phone == deck.device else { return }
            if event["event"] as? String == "done" {
                var summary = event
                if output != nil, let expiry { summary["expires"] = expiry.timeIntervalSince1970 }
                identity = summary
            } else {
                if output == nil { identity = [:] }
                error = event["text"] as? String ?? "Could not read your profile."
            }
        }
    }

    func selectionChanged() {
        detailToken = UUID()
        checkingPhone = false
        details = [:]
        detailError = ""
        refreshProfile()
    }

    func refreshPhone(full: Bool) {
        guard !deck.busy else { return }
        guard let phone = deck.phone else {
            details = [:]
            checkingPhone = false
            detailToken = UUID()
            return
        }
        if checkingPhone && !full { return }
        let token = UUID()
        detailToken = token
        checkingPhone = true
        let id = edits.bundle
        deck.signer.run(["action":"phoneInfo", "device":phone.id, "details":full,"bundle":id]) { [weak self] event in
            guard let self, detailToken == token, phone.id == deck.device else { return }
            checkingPhone = false
            guard deck.phone != nil else { details = [:]; return }
            if event["event"] as? String == "done" {
                details = event
                if edits.bundle != id {
                    details.removeValue(forKey:"installed")
                    details.removeValue(forKey:"installedVersion")
                }
                detailError = ""
            } else {
                details = [:]
                detailError = event["text"] as? String ?? "Phone details unavailable."
            }
        }
    }


    var savedLabel: String? {
        guard certificate == nil, let record = deck.saved else { return nil }
        return record["certificate"] as? String ?? "Saved certificate"
    }

    var ready: Bool {
        guard !deck.busy, !checking, !bundle.isEmpty, let file,
              !PreviewShelf.isExample(file), output == nil else { return false }
        if certificate != nil { return profile != nil && (expiry ?? .distantFuture) > Date() }
        return savedLabel != nil && (deck.expires ?? .distantPast) > Date()
    }

    func resetIdentity() {
        guard !deck.busy else { return }
        certificate = nil
        profile = nil
        imported = nil
        profileToken = UUID()
        identity = [:]
        invalidateExport()
    }

    func useArchive(_ staged: StagedCertificate) {
        guard !deck.busy else { return }
        resetIdentity()
        imported = staged
        certificate = staged.certificate
        profile = staged.profile
        refreshProfile()
    }

    func releaseArchive() {
        guard let staged = imported else { return }
        if !deck.exporting { staged.remove() }
        imported = nil
        certificate = nil
        profile = nil
        if output == nil {
            profileToken = UUID()
            identity = [:]
        }
    }

    func pick(_ ext: String) -> URL? {
        guard !deck.busy else { return nil }
        let p = NSOpenPanel()
        p.canChooseDirectories = false
        p.allowsMultipleSelection = false
        p.allowedFileTypes = ext == "p12" ? ["p12","zip"] : [ext]
        p.prompt = "Choose"
        p.title = ext == "zip" ? "Import Certificate ZIP" : ext == "png" ? "Choose Square PNG" : ext == "p12" ? "Choose Certificate or ZIP" : (ext == "ipa" ? "Choose IPA" : "Choose Provisioning Profile")
        NSApp.activate(ignoringOtherApps: true)
        return p.runModal() == .OK ? p.url : nil
    }

    func setCertificate(_ url: URL) {
        guard !deck.busy else { return }
        resetIdentity()
        certificate = url
    }

    func setProfile(_ url: URL) {
        guard !deck.busy else { return }
        profile = url
        invalidateExport()
        identity = [:]
        refreshProfile()
    }

    func clearFile() {
        guard !deck.busy else { return }
        revision = UUID()
        invalidateExport()
        original = AppFields()
        edits = original
        details.removeValue(forKey:"installed")
        details.removeValue(forKey:"installedVersion")
        minimumOS = ""
        bytes = 0
        extensions = 0
        file = nil
        icon = nil
        refreshProfile()
        bundle = ""
        error = ""
        status = ""
        output = nil
        checking = false
    }

    func acceptDrop(_ providers: [NSItemProvider], archive: ((URL) -> Void)? = nil) -> Bool {
        guard !deck.busy else { return false }
        guard providers.count == 1, let provider = providers.first,
              provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) else {
            return accept([])
        }
        revision = UUID()
        checking = false
        let token = revision
        provider.loadDataRepresentation(forTypeIdentifier:UTType.fileURL.identifier) { [weak self] data, _ in
            let url = data.flatMap { URL(dataRepresentation:$0, relativeTo:nil) }
            Task { @MainActor in
                guard let self, token == self.revision else { return }
                if let url, url.pathExtension.lowercased() == "zip", let archive {
                    archive(url)
                } else {
                    self.accept(url.map { [$0] } ?? [])
                }
            }
        }
        return true
    }

    @discardableResult
    func accept(_ urls: [URL]) -> Bool {
        guard !deck.busy else { return false }
        clearFile()
        guard urls.count == 1, let url = urls.first, url.isFileURL,
              url.pathExtension.lowercased() == "ipa" else {
            error = "Choose one local .ipa file."
            return false
        }
        file = url
        if PreviewShelf.isExample(url) {
            error = "This is a sample. Choose your own IPA to sign."
            return true
        }
        checking = true
        let token = revision
        deck.signer.run(["action":"inspect", "ipa":url.path]) { [weak self] event in
            guard let self, token == revision else { return }
            if event["event"] as? String == "status" {
                if let preview = event["preview"] as? [String:Any],
                   let b64 = preview["icon"] as? String, let data = Data(base64Encoded:b64) {
                    icon = NSImage(data:data)
                }
                return
            }
            checking = false
            bundle = event["bundle"] as? String ?? ""
            guard !bundle.isEmpty else { error = event["text"] as? String ?? "Invalid IPA."; return }
            original = AppFields(name:event["name"] as? String ?? "", bundle:bundle,
                                 version:event["version"] as? String ?? "", build:event["build"] as? String ?? "")
            edits = original
            bytes = (event["bytes"] as? NSNumber)?.int64Value ?? 0
            minimumOS = event["minimumOS"] as? String ?? ""
            extensions = event["extensions"] as? Int ?? 0
        }
        return true
    }

    func sign(password: String) {
        guard ready, let file else { return }
        let changes = edits.changes(from:original)
        let selected = deck.device
        profileToken = UUID()
        deck.exporting = true
        error = ""
        status = "Signing…"
        let reply: DDReply = { [weak self, retainedFiles = imported] event in
            _ = retainedFiles
            guard let self else { return }
            if event["event"] as? String == "status" {
                if let text = event["text"] as? String { status = text }
                return
            }
            deck.exporting = false
            if imported !== retainedFiles { retainedFiles?.remove() }
            status = ""
            if event["event"] as? String == "done", event["bundle"] as? String == edits.bundle,
               let digest = event["fingerprint"] as? String, let path = event["output"] as? String {
                fingerprint = digest
                output = URL(fileURLWithPath:path)
                signedBytes = (event["bytes"] as? NSNumber)?.int64Value ?? 0
                identity = event["profile"] as? [String:Any] ?? [:]
                if selected != deck.device { refreshProfile() }
                deck.scan()
            } else {
                error = event["text"] as? String ?? "Could not sign the IPA."
            }
        }
        if let certificate, let profile {
            deck.signer.run(["action":"export", "ipa":file.path, "expectedBundle":bundle, "edits":changes, "destination":selected,
                             "p12":certificate.path, "provision":profile.path, "password":password], reply:reply)
        } else {
            deck.signer.exportIPA(file, device:selected, bundle:bundle, edits:changes, reply:reply)
        }
    }

    func installSigned() {
        guard canInstall, let output, let phone = deck.phone, let expiry else { return }
        let expected = edits.bundle
        deck.transferring = true
        status = "Verifying signed IPA"
        progress = nil
        error = ""
        destinationReceipt = ""
        installedOn = ""
        deck.signer.run(["action":"signedTransfer","device":phone.id,"ipa":output.path,
                        "expectedBundle":expected,"fingerprint":fingerprint,
                        "expires":expiry.timeIntervalSince1970]) { [weak self] event in
            guard let self else { return }
            if event["event"] as? String == "status" {
                status = event["text"] as? String ?? "Installing"
                progress = event["percent"] as? Int
                return
            }
            deck.transferring = false
            status = ""
            progress = nil
            if event["event"] as? String == "done", event["device"] as? String == phone.id,
               event["bundle"] as? String == expected {
                let link = event["link"] as? String ?? phone.link
                installedOn = phone.id
                destinationReceipt = "Installed on \(phone.name) · \(phone.id.suffix(6).uppercased()) · \(link)"
            } else {
                error = event["text"] as? String ?? "The phone did not confirm installation."
            }
            deck.scan()
        }
    }
}
