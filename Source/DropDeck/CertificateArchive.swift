// DropDeck Preview. December 19, 2026. GPL-3.0.
import AppKit
import SwiftUI

/// Only these two inputs are staged. The ZIP password text never becomes a file.
final class StagedCertificate {
    let directory: URL
    let certificate: URL
    let profile: URL?
    private var observer: NSObjectProtocol?

    init(p12: Data, provision: Data?) throws {
        let fm = FileManager.default
        let path = fm.temporaryDirectory.appendingPathComponent("DropDeckIdentity-" + UUID().uuidString, isDirectory:true)
        directory = path
        certificate = path.appendingPathComponent("Certificate.p12")
        profile = provision == nil ? nil : path.appendingPathComponent("Profile.mobileprovision")
        try fm.createDirectory(at:path,withIntermediateDirectories:false,attributes:[.posixPermissions:0o700])
        do {
            try p12.write(to:certificate,options:.withoutOverwriting)
            try fm.setAttributes([.posixPermissions:0o600],ofItemAtPath:certificate.path)
            if let profile, let provision {
                try provision.write(to:profile,options:.withoutOverwriting)
                try fm.setAttributes([.posixPermissions:0o600],ofItemAtPath:profile.path)
            }
            observer = NotificationCenter.default.addObserver(forName:NSApplication.willTerminateNotification,
                object:nil,queue:.main) { _ in try? FileManager.default.removeItem(at:path) }
        } catch {
            try? fm.removeItem(at:path)
            throw error
        }
    }

    func remove() {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        try? FileManager.default.removeItem(at:directory)
    }
    deinit { remove() }
}

@MainActor
final class CertificateImport: ObservableObject {
    @Published private(set) var working = false
    @Published private(set) var message = ""
    @Published private(set) var failed = false
    private var revision = UUID()

    func cancel() {
        revision = UUID()
        working = false
        message = ""
        failed = false
    }

    func load(_ url: URL, receive: @escaping (StagedCertificate,String) -> Void) {
        guard !working, !DropDeckModel.shared.busy, url.isFileURL else { return }
        cancel()
        let job = revision
        working = true
        message = "Checking certificate ZIP…"
        DispatchQueue.global(qos:.userInitiated).async {
            let reply = Self.readArchive(url)
            DispatchQueue.main.async { [weak self] in
                guard let self, self.revision == job else { return }
                self.working = false
                guard !DropDeckModel.shared.busy, let data = reply["p12"] as? Data,
                      let files = try? StagedCertificate(p12:data, provision:reply["profile"] as? Data) else {
                    self.failed = true
                    self.message = reply["error"] as? String ?? "Could not load the ZIP. Try again."
                    return
                }
                let password = reply["password"] as? String
                self.message = reply["note"] as? String ?? ""
                receive(files,password ?? "")
            }
        }
    }

    nonisolated private static func readArchive(_ url: URL) -> [String:Any] {
        guard let script = Bundle.main.path(forResource:"engine",ofType:"py"),
              let payload = try? JSONSerialization.data(withJSONObject:["path":url.path]) else { return [:] }
        let process = Process()
        let input = Pipe(), output = Pipe()
        process.executableURL = URL(fileURLWithPath:"/usr/bin/python3")
        process.arguments = ["-I","-B",script,"--identity-zip"]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.environment = ["HOME":NSHomeDirectory(),"TMPDIR":NSTemporaryDirectory(),"LC_ALL":"C",
                               "PATH":"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"]
        do {
            try process.run()
            try input.fileHandleForWriting.write(contentsOf:payload)
            try input.fileHandleForWriting.close()
            let bytes = try output.fileHandleForReading.readToEnd() ?? Data()
            process.waitUntilExit()
            guard process.terminationStatus == 0 else { return [:] }
            return try PropertyListSerialization.propertyList(from:bytes,options:[],format:nil) as? [String:Any] ?? [:]
        } catch {
            if process.isRunning { process.terminate() }
            return [:]
        }
    }
}
