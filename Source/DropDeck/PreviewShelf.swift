// DropDeck preview, December 2026. Only this isolated app gets the sample files.
import AppKit
import SwiftUI

@MainActor
enum PreviewShelf {
    private static weak var app: AppDelegate?
    static let exampleFolder = FileManager.default.urls(for:.applicationSupportDirectory, in:.userDomainMask)[0]
        .appendingPathComponent(Bundle.main.bundleIdentifier!, isDirectory:true)
        .appendingPathComponent("Examples", isDirectory:true)
    static let exampleIPA = exampleFolder.appendingPathComponent("Notch Preview Sample.ipa")
    static func isExample(_ url: URL) -> Bool {
        url.resolvingSymlinksInPath().standardizedFileURL.path == exampleIPA.resolvingSymlinksInPath().standardizedFileURL.path
    }
    static func populate() {
        let shelf = ShelfStateViewModel.shared
        let files = [exampleIPA, exampleFolder.appendingPathComponent("Archive - DropDeck.zip")]
        // Shelf actions such as rename and drag must never modify the signed app bundle.
        let manager = FileManager.default
        try? manager.createDirectory(at:exampleFolder, withIntermediateDirectories:true)
        for url in files where !manager.fileExists(atPath:url.path) {
            let sample = Bundle.main.resourceURL!.appendingPathComponent("Examples").appendingPathComponent(url.lastPathComponent)
            try? manager.copyItem(at:sample,to:url)
        }
        let items = files.compactMap { url -> ShelfItem? in
            guard let ref = try? Bookmark(url: url) else { return nil }
            return ShelfItem(kind: .file(bookmark: ref.data))
        }
        shelf.add(items + [ShelfItem(kind: .link(url: URL(string: "https://example.org/")!))])
    }
    static func start(_ controller: AppDelegate) {
        app = controller
        controller.coordinator.firstLaunch = false
        controller.coordinator.helloAnimationRunning = false
        Task { @MainActor in
            #if CAPTURE
            await CaptureSession.run(controller)
            #else
            try? await Task.sleep(for: .milliseconds(450))
            if !UserDefaults.standard.bool(forKey: "previewOpened") {
                UserDefaults.standard.set(true, forKey: "previewOpened")
                if ShelfStateViewModel.shared.isEmpty { populate() }
            }
            present()
            #endif
        }
    }
    static func show() {
        if ShelfStateViewModel.shared.isEmpty { populate() }
        present()
    }
    static func present() {
        guard let app else { return }
        app.coordinator.currentView = .shelf
        withAnimation(.interactiveSpring(response: 0.38, dampingFraction: 0.8, blendDuration: 0)) {
            if app.windows.isEmpty { app.vm.open() }
            else { (app.viewModels[app.coordinator.selectedScreenUUID] ?? app.viewModels.values.first)?.open() }
        }
    }
}
