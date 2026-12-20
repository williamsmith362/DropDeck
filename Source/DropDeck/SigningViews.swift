// DropDeck preview. GPL-3.0. December 2026.
import SwiftUI
import AppKit

@MainActor
struct SigningSettings: View {
    @ObservedObject private var deck = DropDeckModel.shared
    @State private var certificate: URL?
    @State private var profile: URL?
    @State private var password = ""
    @State private var forget = false
    @StateObject private var archive = CertificateImport()
    @State private var imported: StagedCertificate?
    private func chooseCertificate(_ url: URL) {
        if url.pathExtension.lowercased() == "zip" {
            archive.load(url) { files, supplied in
                imported = files
                certificate = files.certificate
                profile = files.profile
                password = supplied
                deck.settingsMessage = ""
            }
        } else {
            if imported != nil { reset() }
            archive.cancel()
            certificate = url
            password = ""
        }
    }
    private func pick(_ ext: String) -> URL? {
        let p = NSOpenPanel()
        p.allowedFileTypes = ext == "p12" ? ["p12","zip"] : [ext]
        p.canChooseDirectories = false
        p.allowsMultipleSelection = false
        return p.runModal() == .OK ? p.url : nil
    }
    private func reset() {
        archive.cancel()
        imported?.remove()
        imported = nil
        password = ""
        certificate = nil
        profile = nil
    }
    var body: some View {
        Form {
            Section {
                HStack {
                    Picker("Destination", selection: Binding(get: { deck.device }, set: { id in
                        reset()
                        deck.select(id)
                    })) {
                        Text(deck.scanning ? "Looking for iPhones…" : "Choose iPhone").tag("")
                        ForEach(deck.devices) { p in Text(p.label).tag(p.id) }
                        if deck.phone == nil && !deck.device.isEmpty {
                            Text(deck.destination).tag(deck.device)
                        }
                    }
                    Button { deck.scan() } label: {
                        if deck.scanning { ProgressView().controlSize(.small) }
                        else { Image(systemName:"arrow.clockwise") }
                    }.help("Refresh paired phones")
                }.disabled(deck.busy || deck.scanning)
                if !deck.scanMessage.isEmpty {
                    Text(deck.scanMessage).font(.callout).foregroundStyle(.secondary)
                }
            } header: { Text("iPhone") }
            Section {
                if let date = deck.expires {
                    LabeledContent(date > Date() ? "Valid until" : "Expired") {
                        Text(date, style: .date)
                    }
                }
                LabeledContent("Certificate") {
                    Button(certificate?.lastPathComponent ?? "Choose .p12 or ZIP…") {
                        if let url = pick("p12") { chooseCertificate(url) }
                    }.lineLimit(1).truncationMode(.middle)
                }
                LabeledContent("Provisioning profile") {
                    Button(profile?.lastPathComponent ?? "Choose .mobileprovision…") {
                        if let url = pick("mobileprovision") { archive.cancel(); profile = url }
                    }.lineLimit(1).truncationMode(.middle)
                }
                SecureField("P12 password", text:$password)
                if !archive.message.isEmpty { Text(archive.message).font(.callout).foregroundStyle(.secondary) }
                HStack {
                    if deck.saved != nil {
                        Button("Forget…", role:.destructive) { forget = true }
                    }
                    Spacer()
                    Button(deck.saving ? "Checking…" : "Check & save") {
                        if let certificate, let profile {
                            archive.cancel()
                            deck.save(certificate, profile, password:password) { reset() }
                            password = ""
                        }
                    }.disabled(deck.scanning || deck.phone == nil || certificate == nil || profile == nil)
                }
                if !deck.settingsMessage.isEmpty {
                    Text(deck.settingsMessage).font(.callout).textSelection(.enabled)
                }
            } header: { Text("Signing identity") }
              footer: { Text("Signing runs on this Mac. The preview uses its own Keychain entry and keeps the original bundle ID.") }
              .disabled(deck.busy || archive.working)
            Section {
                Button("Choose IPA…") {
                    SettingsWindowController.shared.close()
                    deck.choose()
                }.disabled(deck.busy)
            } footer: { Text("You can also right-click an IPA on the shelf and choose Install IPA.") }
        }
        .formStyle(.grouped)
        .navigationTitle("IPA Signing")
        .onAppear { deck.scan() }
        .onDisappear { reset() }
        .alert("Forget this signing identity?",isPresented:$forget) {
            Button("Cancel",role:.cancel) {}
            Button("Forget",role:.destructive) { deck.forget(); reset() }
        } message: {
            Text("Only this preview’s saved files and password for this phone will be removed.")
        }
    }
}

@MainActor
struct IPAReview: View {
    @ObservedObject private var deck = DropDeckModel.shared
    let url: URL
    private var detail: String {
        if !deck.status.isEmpty { return deck.status }
        if deck.isExample { return "Preview sample only. Choose your own IPA to install." }
        if deck.scanning { return deck.destination }
        if deck.phone == nil { return "Choose your iPhone in IPA Signing." }
        if deck.saved == nil { return "Set up signing for " + deck.destination + "." }
        if (deck.expires ?? .distantPast) <= Date() { return "Signing identity expired." }
        return deck.destination
    }
    var body: some View {
        VStack(spacing: 6) {
            HStack(spacing: 6) {
                Button { deck.back() } label: {
                    Label("Shelf",systemImage:"chevron.left")
                }.disabled(deck.installing)
                Spacer()
                Button { deck.signingSettings() } label: {
                    Label("IPA Signing",systemImage:"signature")
                }
            }
            .font(.system(.callout, design:.rounded).weight(.medium))
            .buttonStyle(.plain).foregroundStyle(.secondary)
            HStack(spacing:12) {
                Image(nsImage:deck.icon ?? NSWorkspace.shared.icon(forFile:url.path))
                    .resizable().scaledToFit().frame(width:42,height:42)
                    .clipShape(RoundedRectangle(cornerRadius:9))
                VStack(alignment:.leading,spacing:3) {
                    Text(deck.name).font(.system(.headline, design:.rounded))
                    Text(deck.bundle.isEmpty ? url.lastPathComponent : deck.bundle)
                        .font(.callout).foregroundStyle(.secondary)
                }.lineLimit(1).truncationMode(.middle)
                Spacer(minLength:0)
                if deck.installing || deck.inspecting {
                    if let pct = deck.percent { Text("\(pct)%").monospacedDigit() }
                    else { ProgressView().controlSize(.small) }
                } else if deck.success == true {
                    Button("Done") { deck.back() }
                } else if deck.isExample {
                    Button("Choose IPA…") { deck.choose() }
                } else if !deck.bundle.isEmpty && !deck.ready {
                    Button("Set up…") { deck.signingSettings() }
                } else {
                    Button("Install IPA") { deck.install() }.disabled(!deck.ready)
                }
            }
            HStack(spacing:5) {
                if deck.success == false { Image(systemName:"exclamationmark.triangle") }
                Text(detail).lineLimit(2).truncationMode(.tail).help(detail)
                Spacer(minLength:0)
            }
            .font(.callout).foregroundStyle(.secondary)
        }
        .padding(.horizontal,12)
        .frame(maxWidth:.infinity,maxHeight:.infinity)
        .background(notchBlack, in:RoundedRectangle(cornerRadius:16))
        .overlay { RoundedRectangle(cornerRadius:16).strokeBorder(.white.opacity(0.1), lineWidth:1).allowsHitTesting(false) }
    }
}

@MainActor
struct InstallActivity: View {
    @EnvironmentObject var vm: BoringViewModel
    @ObservedObject private var deck = DropDeckModel.shared
    var body: some View {
        HStack(spacing:0) {
            Image(systemName: "arrow.down.app").frame(width:42)
            Color.clear.frame(width:vm.closedNotchSize.width)
            Group {
                if let done = deck.success { Image(systemName:done ? "checkmark" : "exclamationmark.triangle") }
                else if let p = deck.percent { Text("\(p)%").monospacedDigit() }
                else { ProgressView().controlSize(.small) }
            }.frame(width:42)
        }
        .frame(height:vm.effectiveClosedNotchHeight)
        .font(.caption).accessibilityLabel(Text(deck.status))
    }
}

@MainActor
struct ConnectedBatteries: View {
    @ObservedObject private var deck = DropDeckModel.shared
    @State private var readings = [String]()
    @State private var refreshing = false
    private func refresh() {
        guard !refreshing else { return }
        refreshing = true
        let device = deck.device
        deck.signer.run(["action":"batteries", "device":device]) { report in
            refreshing = false
            guard deck.device == device else { return }
            var rows = [String]()
            if let phone = report["phone"] as? [String:Any], let pct = phone["percent"] as? Int {
                rows.append("iPhone  \(pct)%" + (phone["charging"] as? Bool == true ? " ⚡︎" : ""))
            }
            for item in report["accessories"] as? [[String:Any]] ?? [] {
                guard let name = item["name"] as? String, let levels = item["levels"] as? [String:Int] else { continue }
                let labels = ["Left","Right","Case","Battery"].compactMap { key -> String? in
                    guard let percent = levels[key] else { return nil }
                    return (key == "Battery" ? "" : key + " ") + "\(percent)%"
                }
                if !labels.isEmpty { rows.append(name + "  " + labels.joined(separator:" · ")) }
            }
            readings = rows
        }
    }
    var body: some View {
        VStack(alignment:.leading, spacing:6) {
            HStack {
                Text("Connected devices").fontWeight(.medium)
                Spacer()
                Button { refresh() } label: { Image(systemName:"arrow.clockwise") }
                    .buttonStyle(.plain).disabled(refreshing)
            }
            if readings.isEmpty { Text(refreshing ? "Checking…" : "No battery readings").foregroundStyle(.secondary) }
            ForEach(readings.indices,id:\.self) { i in Text(readings[i]).fixedSize(horizontal:false,vertical:true) }
        }
        .font(.callout).padding(.vertical,6)
        .task {
            while !Task.isCancelled {
                refresh()
                do { try await Task.sleep(for:.seconds(25)) } catch { return }
            }
        }
    }
}
