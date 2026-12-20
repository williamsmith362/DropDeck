// DropDeck Preview. December 19, 2026. GPL-3.0.
import SwiftUI
import AppKit

@MainActor
final class SigningPopover: NSObject, NSPopoverDelegate, ObservableObject {
    @Published private(set) var showing = false
    private let archive = CertificateImport()
    weak var anchor: NSView?
    private(set) var popover: NSPopover?

    func toggle() {
        if showing { close(); return }
        guard let anchor, anchor.window != nil else { return }
        let panel = NSPopover()
        // Keep the drop target available while the user switches to Finder.
        panel.behavior = .applicationDefined
        panel.appearance = NSAppearance(named:.darkAqua)
        panel.delegate = self
        let host = NSHostingController(rootView: QuickSigningView(archive:archive) { [weak self] in self?.close() })
        host.sizingOptions = [.preferredContentSize]
        panel.contentViewController = host
        panel.contentSize = host.view.fittingSize
        popover = panel
        SharingStateManager.shared.beginInteraction()
        showing = true
        panel.show(relativeTo:anchor.bounds, of:anchor, preferredEdge:.minY)
        DispatchQueue.main.asyncAfter(deadline:.now() + 0.5) { [weak self, weak panel] in
            if let self, let panel, self.popover === panel && !panel.isShown { self.finish() }
        }
    }

    func close() {
        guard showing else { return }
        archive.cancel()
        QuickSignModel.shared.releaseArchive()
        popover?.close()
    }
    func popoverDidClose(_ notification: Notification) { finish() }
    private func finish() {
        guard showing else { return }
        archive.cancel()
        QuickSignModel.shared.releaseArchive()
        popover = nil
        showing = false
        SharingStateManager.shared.endInteraction()
    }
}

private struct SigningAnchor: NSViewRepresentable {
    let owner: SigningPopover
    func makeNSView(context: Context) -> NSView {
        let anchor = NSView(frame:.zero)
        owner.anchor = anchor
        return anchor
    }
    func updateNSView(_ view: NSView, context: Context) { owner.anchor = view }
}

struct QuickSigningButton: View {
    @StateObject private var controller = SigningPopover()
    var body: some View {
        Button { controller.toggle() } label: {
            Image(systemName:"signature")
                .font(.system(size:13.5,weight:.medium))
                .foregroundStyle(.white)
                .frame(width:30,height:30)
                .background(controller.showing ? Color.white.opacity(0.11) : notchBlack, in:Circle())
                .contentShape(Rectangle())
        }
        .background(SigningAnchor(owner:controller).frame(width:30,height:30))
        .buttonStyle(.plain)
        .accessibilityLabel("Sign IPA")
        .help("Sign IPA")
        .onDisappear { controller.close() }
        #if CAPTURE
        .onAppear { CaptureSession.button = controller }
        #endif
    }
}

@MainActor
struct QuickSigningView: View {
    @ObservedObject private var deck = DropDeckModel.shared
    @ObservedObject private var draft = QuickSignModel.shared
    @ObservedObject var archive: CertificateImport
    let dismiss: () -> Void
    @State private var password = ""
    @State private var targeted = false
    @State private var zipTargeted = false
    @State private var savingIdentity = false
    @State private var editing = AppFields()
    @State private var page: Panel = .main
    private enum Panel: Equatable { case main, phone, edit }
    private let muted = Color.white.opacity(0.60)
    private let surface = Color.white.opacity(0.085)
    private var signed: Bool { draft.output != nil }
    private var summary: String {
        guard let phone = deck.phone else {
            if deck.scanning { return "Looking for iPhones…" }
            return deck.devices.isEmpty ? "Connect with USB or Wi-Fi" : "Select a destination"
        }
        var parts = [phone.link]
        if let os = draft.details["os"] as? String, !os.isEmpty { parts.append("iOS " + os) }
        if let pct = draft.details["percent"] as? Int { parts.append("\(pct)%") }
        return parts.joined(separator: "  ·  ")
    }
    private func importZIP(_ url:URL) {
        savingIdentity = false
        archive.load(url) { files, supplied in
            password = supplied
            draft.useArchive(files)
        }
    }
    private func chooseFile() {
        if let url = draft.pick("ipa") { savingIdentity = false; draft.accept([url]) }
    }
    private func startEditing() {
        editing = draft.edits
        page = .edit
    }
    private func rescan() {
        if !deck.busy && !deck.scanning { deck.scan() }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 11) {
            HStack(spacing: 7) {
                if page != .main {
                    Button { page = .main } label: {
                        Image(systemName: "chevron.left").frame(width: 18, height: 22)
                    }.accessibilityLabel("Back")
                }
                Text(page == .phone ? "Destination" : page == .edit ? "Edit app" : signed ? "Signed IPA" : "Sign IPA")
                    .font(.system(size: 15, weight: .medium))
                Spacer()
                if page == .phone { refreshButton }
                if page == .edit {
                    Button("Reset") { editing = draft.original }.foregroundStyle(muted)
                }
                Button { password = ""; dismiss() } label: {
                    Image(systemName: "xmark.circle.fill").font(.system(size: 16))
                        .foregroundStyle(.white.opacity(0.54),.white.opacity(0.13)).frame(width:22,height:22)
                }.accessibilityLabel("Close").keyboardShortcut(.cancelAction)
            }
            switch page {
            case .main: main
            case .phone: phonePanel
            case .edit: editor
            }
        }
        .font(.system(size: 12))
        .buttonStyle(.plain)
        .foregroundStyle(.white)
        .frame(width: 264, alignment: .leading)
        .padding(15)
        .fixedSize(horizontal: false, vertical: true)
        .background(Color.black.ignoresSafeArea())
        .preferredColorScheme(.dark)
        .onAppear {
            draft.selectionChanged()
            draft.refreshPhone(full: false)
            rescan()
        }
        .onDisappear { password = "" }
        .onChange(of: deck.scanning) { _, running in
            if !running { draft.refreshPhone(full: page == .phone) }
        }
        .onChange(of: deck.device) { _, _ in
            draft.selectionChanged()
            draft.refreshPhone(full: page == .phone)
        }
        .onChange(of: page) { _, value in
            if value == .phone { draft.refreshPhone(full: true) }
        }
        .task {
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(15)) } catch { break }
                rescan()
            }
        }
    }
    private var refreshButton: some View {
        Button { rescan() } label: {
            if deck.scanning || draft.checkingPhone {
                ProgressView().controlSize(.small).frame(width: 22,height: 22)
            } else {
                Image(systemName: "arrow.clockwise").frame(width: 22,height: 22)
            }
        }
        .foregroundStyle(muted)
        .disabled(deck.busy || deck.scanning || draft.checkingPhone)
        .accessibilityLabel("Refresh phones")
    }
    private var phoneCard: some View {
        HStack(spacing: 4) {
            Button { page = .phone } label: {
                HStack(spacing: 9) {
                    Image(systemName: "iphone").font(.system(size: 19))
                    VStack(alignment:.leading,spacing:3) {
                        HStack(spacing: 5) {
                            Text((draft.details["name"] as? String) ?? deck.phone?.name ?? "Choose iPhone").lineLimit(1).fontWeight(.medium)
                            if let phone = deck.phone {
                                Text(String(phone.id.suffix(6)).uppercased()).font(.system(size:10,design:.monospaced))
                                    .foregroundStyle(muted).fixedSize()
                            }
                        }
                        Text(summary).font(.system(size:11)).foregroundStyle(muted).lineLimit(1)
                    }
                    Spacer(minLength:0)
                    Image(systemName:"chevron.right").font(.system(size:10)).foregroundStyle(muted)
                }.contentShape(Rectangle())
            }.accessibilityLabel("Destination, \(deck.phone?.name ?? "Choose iPhone"), \(summary)")
            refreshButton
        }.padding(10).background(surface,in:RoundedRectangle(cornerRadius:10))
    }
    @ViewBuilder private var main: some View {
        if !signed {
            identityCard
                .overlay(RoundedRectangle(cornerRadius:10).stroke(zipTargeted ? Color.white : .clear))
                .onDrop(of:[.fileURL],isTargeted:$zipTargeted) { providers in
                    draft.acceptDrop(providers,archive:importZIP)
                }
                .disabled(deck.busy || archive.working)
        }
        fileCard.disabled(deck.busy || archive.working)
        phoneCard
        if let url = draft.output {
            HStack(spacing: 6) {
                Button {
                    NSWorkspace.shared.activateFileViewerSelecting([url])
                } label: {
                    Label("Show in Finder",systemImage:"folder")
                }.help(url.lastPathComponent)
                Spacer()
                Button("Sign again") {
                    draft.invalidateExport()
                    draft.refreshProfile()
                }.disabled(deck.busy)
            }.foregroundStyle(muted).font(.system(size:11))
        }
        if !archive.message.isEmpty && !signed && draft.status.isEmpty { note(archive.message,warning:archive.failed) }
        else if !draft.error.isEmpty { note(draft.error,warning:true) }
        else if savingIdentity && !deck.settingsMessage.isEmpty {
            note(deck.settingsMessage,warning:!deck.saving)
        }
        else if !draft.status.isEmpty {
            HStack {
                ProgressView().controlSize(.small)
                Text(draft.status).lineLimit(2)
                if let value = draft.progress { Spacer(); Text("\(value)%").monospacedDigit() }
            }
        } else if !draft.destinationReceipt.isEmpty && draft.installedOn == deck.device {
            note(draft.destinationReceipt)
        } else if let issue = draft.eligibilityWarning {
            note(issue,warning:true)
        } else if let issue = draft.scopeWarning {
            note(issue,warning:true)
        } else if signed && deck.phone == nil {
            note("Your file is saved. Connect a paired iPhone to install it.")
        } else if signed && draft.eligible == nil {
            note("Checking the signed profile for this phone…")
        } else if signed, let expiry = draft.expiry {
            note("Signed  ·  Expires \(expiry.formatted(date:.abbreviated,time:.omitted))")
        }
        if signed {
            let done = !draft.installedOn.isEmpty && draft.installedOn == deck.device
            action(done ? "Installed" : (deck.transferring ? "Installing…" : "Install"), symbol:done ? "checkmark" : "arrow.down.to.line", enabled:draft.canInstall) {
                draft.installSigned()
            }
        } else {
            action(deck.exporting ? "Signing…" : "Sign", symbol:"signature",enabled:draft.ready && !archive.working) {
                archive.cancel()
                savingIdentity = false
                draft.sign(password:password)
                password = ""
            }
        }
    }
    private func note(_ text: String, warning: Bool = false) -> some View {
        HStack(alignment:.firstTextBaseline,spacing:5) {
            if warning { Image(systemName:"exclamationmark.triangle") }
            Text(text).textSelection(.enabled).fixedSize(horizontal:false,vertical:true)
        }.foregroundStyle(warning ? Color.white : muted).font(.system(size:11))
    }
    private func action(_ label:String, symbol:String, enabled:Bool, run:@escaping () -> Void) -> some View {
        Button(action:run) {
            Label(label,systemImage:symbol)
                .font(.system(size:13,weight:.medium))
                .frame(maxWidth:.infinity,minHeight:34)
                .foregroundStyle(enabled ? Color.black : muted)
                .background(enabled ? Color.white : surface,in:RoundedRectangle(cornerRadius:8))
                .contentShape(Rectangle())
        }.disabled(!enabled)
    }
    private func pickerRow(_ title:String, symbol:String, select:@escaping () -> Void) -> some View {
        Button(action:select) {
            HStack(spacing:8) {
                Image(systemName:symbol).frame(width:16)
                Text(title).lineLimit(1).truncationMode(.middle)
                Spacer(minLength:3)
                Image(systemName:"chevron.up.chevron.down").font(.system(size:10)).foregroundStyle(muted)
            }.frame(minHeight:20).contentShape(Rectangle())
        }
    }
    private var identityCard: some View {
        VStack(alignment:.leading, spacing:8) {
            HStack(spacing:8) {
                pickerRow(draft.certificate?.lastPathComponent ?? draft.savedLabel ?? "Choose certificate or ZIP",symbol:"checkmark.seal") {
                    if let url = draft.pick("p12") {
                        if url.pathExtension.lowercased() == "zip" {
                            importZIP(url)
                        } else {
                            archive.cancel()
                            password = ""
                            savingIdentity = false
                            draft.setCertificate(url)
                        }
                    }
                }
                if draft.certificate != nil {
                    Button { archive.cancel(); savingIdentity = false; password = ""; draft.resetIdentity() } label: {
                        Image(systemName:"xmark.circle").foregroundStyle(muted)
                    }.accessibilityLabel("Clear certificate")
                } else if draft.savedLabel != nil {
                    Button("ZIP…") { if let url = draft.pick("zip") { importZIP(url) } }
                        .help("Import a certificate ZIP")
                }
            }
            if draft.certificate != nil {
                Divider()
                pickerRow(draft.profile?.lastPathComponent ?? "Choose profile", symbol:"doc.badge.gearshape") {
                    if let url = draft.pick("mobileprovision") { archive.cancel(); savingIdentity = false; draft.setProfile(url) }
                }
                Divider()
                HStack(spacing:8) {
                    Image(systemName:"lock").frame(width:16).foregroundStyle(muted)
                    SecureField("P12 password",text:$password).textFieldStyle(.plain)
                        .onChange(of:password) { old, new in
                            if !old.isEmpty && !archive.working { archive.cancel() }
                        }
                }.frame(height:20)
            }
            if let expiry = draft.expiry {
                HStack(spacing: 4) {
                    Text("Expires " + expiry.formatted(date:.abbreviated,time:.omitted)).lineLimit(1).minimumScaleFactor(0.86)
                        .help(draft.certificate == nil ? "Signing identity expiration" : "Profile expiration. The certificate is checked on signing.")
                        .foregroundStyle(muted)
                    Spacer(minLength:1)
                    if let cert = draft.certificate, let profile = draft.profile, deck.phone != nil, deck.saved == nil {
                        Button("Save to Keychain") {
                            archive.cancel()
                            savingIdentity = true
                            deck.save(cert,profile,password:password) {
                                savingIdentity = false
                                password = ""
                                draft.resetIdentity()
                            }
                        }
                        .disabled(deck.scanning || draft.eligibilityWarning != nil)
                        .help("Save the signing files for this phone and store the P12 password in Keychain")
                    } else if draft.savedLabel != nil {
                        Label("Saved",systemImage:"key").foregroundStyle(muted)
                    }
                }.font(.system(size:11))
            }
        }.padding(10).background(surface,in:RoundedRectangle(cornerRadius:10))
    }
    private func version(_ fields:AppFields) -> String {
        var parts = [String]()
        if !fields.version.isEmpty { parts.append("v" + fields.version) }
        if !fields.build.isEmpty { parts.append("Build " + fields.build) }
        let size = signed ? draft.signedBytes : draft.bytes
        if size > 0 { parts.append(ByteCountFormatter.string(fromByteCount:size,countStyle:.file)) }
        return parts.joined(separator:"  ·  ")
    }
    private var fileCard: some View {
        VStack(alignment:.leading,spacing:10) {
            if let file = draft.file {
                HStack(spacing:10) {
                    Image(nsImage:draft.currentIcon ?? NSWorkspace.shared.icon(forFile:file.path))
                        .resizable().scaledToFit().frame(width:39,height:39)
                        .clipShape(RoundedRectangle(cornerRadius:8))
                    VStack(alignment:.leading,spacing:3) {
                        Text(draft.edits.name.isEmpty ? file.lastPathComponent : draft.edits.name)
                            .font(.system(size:13,weight:.medium)).lineLimit(1).truncationMode(.middle)
                        Text(draft.checking ? "Reading IPA…" : draft.edits.bundle)
                            .lineLimit(1).truncationMode(.middle).help(draft.edits.bundle).textSelection(.enabled)
                        if !draft.bundle.isEmpty { Text(version(draft.edits)).lineLimit(1) }
                    }.font(.system(size:11))
                    Spacer(minLength:0)
                    Button { draft.clearFile() } label: {
                        Image(systemName:"xmark").foregroundStyle(muted).frame(width:16,height:24)
                    }.accessibilityLabel("Remove IPA")
                }
                Divider()
                HStack {
                    Button { startEditing() } label: { Label("Edit app",systemImage:"pencil") }
                        .disabled(draft.bundle.isEmpty)
                    Spacer()
                    Button("Choose IPA…") { chooseFile() }.foregroundStyle(muted)
                }
            } else {
                Button { chooseFile() } label: {
                    VStack(spacing:5) {
                        Image(systemName:"arrow.down.doc").font(.system(size:24,weight:.light)).padding(.bottom,3)
                        Text(targeted ? "Release to add IPA" : "Drop an IPA here").font(.system(size:13,weight:.medium))
                        Text("Choose IPA…").foregroundStyle(muted).font(.system(size:11))
                    }.frame(maxWidth:.infinity,minHeight:94).contentShape(Rectangle())
                }
            }
        }
        .padding(12).frame(maxWidth:.infinity)
        .background(.white.opacity(targeted ? 0.13 : 0.035),in: RoundedRectangle(cornerRadius:12))
        .overlay(RoundedRectangle(cornerRadius:12).strokeBorder(.white.opacity(targeted ? 0.8 : 0.23),
                    style:StrokeStyle(lineWidth:1,dash:draft.file == nil || targeted ? [5,5] : [])).allowsHitTesting(false))
        .onDrop(of:[.fileURL],isTargeted:$targeted) { draft.acceptDrop($0,archive:importZIP) }
    }
    private func field(_ name: String, text: Binding<String>) -> some View {
        VStack(alignment:.leading,spacing:5) {
            Text(name).font(.system(size:11)).foregroundStyle(muted)
            TextField(name,text:text).textFieldStyle(.plain).padding(.horizontal,9).frame(height:30)
                .background(surface,in:RoundedRectangle(cornerRadius:7))
        }
    }
    private var editor: some View {
        VStack(alignment:.leading,spacing:11) {
            HStack(spacing:10) {
                if let image = editing.icon.flatMap({NSImage(contentsOf:$0)}) ?? draft.icon {
                    Image(nsImage:image).resizable().scaledToFit().frame(width:36,height:36)
                        .clipShape(RoundedRectangle(cornerRadius:8))
                } else {
                    Image(systemName:"app.dashed").font(.system(size:28,weight:.light))
                }
                Button {
                    if let image = draft.pick("png") { editing.icon = image }
                } label: {
                    VStack(alignment:.leading,spacing:2) {
                        Text("Choose app icon…")
                        Text(editing.icon?.lastPathComponent ?? "Square PNG").foregroundStyle(muted)
                            .font(.system(size:11)).lineLimit(1).truncationMode(.middle)
                    }
                }
                Spacer()
                if editing.icon != nil {
                    Button { editing.icon = nil } label: { Image(systemName:"xmark.circle") }
                        .accessibilityLabel("Restore app icon")
                }
            }
            field("App name",text:$editing.name)
            field("Bundle ID",text:$editing.bundle)
            HStack(spacing:9) {
                field("Version",text:$editing.version)
                field("Build",text:$editing.build)
            }
            if let error = editing.problem(from:draft.original) {
                note(error,warning:true)
            } else if editing.bundle != draft.original.bundle && draft.extensions > 0 {
                note("This IPA contains extensions. Their identifiers and profiles must also match.",warning:true)
            } else {
                note("Changes apply to a new signed copy. Your original IPA stays untouched.")
            }
            action("Done",symbol:"checkmark",enabled:editing.problem(from:draft.original) == nil && !deck.busy) {
                draft.apply(editing)
                page = .main
            }
        }
    }
    private func row(_ label:String, _ value:String) -> some View {
        HStack(alignment:.firstTextBaseline,spacing:10) {
            Text(label).foregroundStyle(muted).fixedSize()
            Spacer(minLength:0)
            Text(value.isEmpty ? "Unknown" : value)
                .multilineTextAlignment(.trailing).lineLimit(2).truncationMode(.middle)
                .textSelection(.enabled)
        }.font(.system(size:11.5))
    }
    private var appState: String {
        if draft.installedOn == deck.device && !deck.device.isEmpty { return "Installed" }
        if draft.checkingPhone { return "Checking…" }
        guard let installed = draft.details["installed"] as? Bool else { return "Unknown" }
        if !installed { return "Not installed" }
        if let v = draft.details["installedVersion"] as? String, !v.isEmpty { return "Installed · v" + v }
        return "Installed"
    }
    private var battery: String {
        guard let pct = draft.details["percent"] as? Int else { return "Unavailable" }
        return "\(pct)%" + (draft.details["charging"] as? Bool == true ? " · Charging" : "")
    }
    private var storage: String {
        guard let free = draft.details["available"] as? NSNumber else { return "Unavailable" }
        let bytes = ByteCountFormatter()
        bytes.allowedUnits = .useGB
        bytes.countStyle = .decimal
        let amount = bytes.string(fromByteCount:free.int64Value)
        if let total = draft.details["capacity"] as? NSNumber {
            return amount + " of " + bytes.string(fromByteCount:total.int64Value)
        }
        return amount
    }
    private var phonePanel: some View {
        VStack(alignment:.leading,spacing:11) {
            if deck.devices.isEmpty {
                note(deck.scanning ? "Looking for paired phones…" : (deck.scanMessage.isEmpty ? "Connect your iPhone by USB and trust this Mac. For Wi-Fi, enable Wi-Fi sync in Finder." : deck.scanMessage))
            } else {
                Menu {
                    ForEach(deck.devices, id:\.id) { device in
                        Button {
                            deck.select(device.id)
                        } label: {
                            if device.id == deck.device { Label(device.label,systemImage:"checkmark") }
                            else { Text(device.label) }
                        }
                    }
                } label: {
                    Text(deck.phone?.label ?? "Choose iPhone").lineLimit(1).truncationMode(.middle)
                        .frame(maxWidth:.infinity,alignment:.leading)
                }.menuStyle(.borderlessButton).frame(maxWidth:.infinity).padding(9)
                    .background(surface,in:RoundedRectangle(cornerRadius:8)).disabled(deck.busy)
            }
            if let phone = deck.phone {
                VStack(spacing:8) {
                    if let name = draft.details["name"] as? String, name != phone.name { row("Device",name) }
                    row("Install via",phone.link)
                    let routes = draft.details["routes"] as? [String] ?? []
                    if routes.count > 1 { row("Connections",routes.joined(separator:" · ")) }
                    row("Bluetooth",draft.details["bluetooth"] as? String ?? "Unknown")
                    row("Model",draft.details["model"] as? String ?? "Unknown")
                    row("iOS",draft.details["os"] as? String ?? "Unknown")
                    row("Battery",battery)
                    row("Available",storage)
                }.padding(11).background(surface,in:RoundedRectangle(cornerRadius:10))
                if !draft.detailError.isEmpty { note(draft.detailError,warning:true) }
            }
            if !draft.edits.bundle.isEmpty || !draft.identity.isEmpty || draft.savedLabel != nil {
                VStack(spacing:8) {
                    if !draft.edits.bundle.isEmpty {
                        row("Bundle ID",draft.edits.bundle)
                        if !draft.minimumOS.isEmpty { row("Minimum iOS",draft.minimumOS) }
                        if deck.phone != nil { row("On this phone",appState) }
                    }
                    if let team = draft.identity["team"] as? String { row("Team",team) }
                    if let allowed = draft.identity["allowed"] as? String { row("Profile",allowed) }
                    if let eligible = draft.eligible, deck.phone != nil { row("Device covered",eligible ? "Yes" : "No") }
                    if let expiry = draft.expiry { row("Expires",expiry.formatted(date:.abbreviated,time:.omitted)) }
                }.padding(11).background(surface,in:RoundedRectangle(cornerRadius:10))
            }
            if let issue = draft.eligibilityWarning ?? draft.scopeWarning {
                note(issue,warning:true)
            } else if deck.phone != nil {
                note("Installation uses USB or Wi-Fi. Bluetooth is shown when macOS can identify this phone.")
            }
            action("Done",symbol:"checkmark",enabled:true) { page = .main }
        }
    }
}
