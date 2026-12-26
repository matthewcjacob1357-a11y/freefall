import AppKit
import AVFoundation
import Speech
import SwiftUI

// Compact floating overlay: one pill, a prompt, and a mic. Routing stays in
// the menu bar so the bar itself stays as small as the reference UI.

enum MicState: String {
    case idle, listening, thinking
}

@MainActor
final class OverlayModel: ObservableObject {
    @Published var prompt = ""
    @Published var reply = ""
    @Published var error = ""
    @Published var mic: MicState = .idle
    @Published var statusLine = "Checking plans"
    var port = 8766
    let speech = OnDeviceMic()

    var placeholder: String {
        switch mic {
        case .idle: return "Control computer"
        case .listening: return "Listening"
        case .thinking: return "Thinking"
        }
    }

    func startServer() {
        port = DashboardProcess.shared.ensureRunning()
        refreshStatus()
    }

    func refreshStatus() {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/status") else { return }
        URLSession.shared.dataTask(with: url) { data, _, _ in
            guard let data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let pick = obj["pick"] as? String
            else { return }
            DispatchQueue.main.async { self.statusLine = pick }
        }.resume()
    }

    func toggleMic() {
        if mic == .listening {
            speech.stop()
            mic = .idle
            if !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                submit()
            }
            return
        }
        error = ""
        reply = ""
        mic = .listening
        speech.start { [weak self] text, done in
            guard let self else { return }
            self.prompt = text
            if done {
                self.mic = .idle
                self.submit()
            }
        } failed: { [weak self] message in
            self?.mic = .idle
            self?.error = message
        }
    }

    func submit() {
        let text = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, mic != .thinking else { return }
        mic = .thinking
        error = ""
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/api/ask")!)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: ["prompt": text])
        URLSession.shared.dataTask(with: request) { data, _, err in
            DispatchQueue.main.async {
                self.mic = .idle
                if let err {
                    self.error = err.localizedDescription
                    return
                }
                guard let data,
                      let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
                else {
                    self.error = "No reply from the local router."
                    return
                }
                if let message = obj["error"] as? String {
                    self.error = message
                    return
                }
                self.reply = (obj["reply"] as? String) ?? ""
            }
        }.resume()
    }
}

final class OnDeviceMic {
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private let recognizer = SFSpeechRecognizer(locale: Locale.current)

    func start(update: @escaping (String, Bool) -> Void, failed: @escaping (String) -> Void) {
        SFSpeechRecognizer.requestAuthorization { status in
            DispatchQueue.main.async {
                guard status == .authorized else {
                    failed("Allow Speech Recognition in System Settings.")
                    return
                }
                AVCaptureDevice.requestAccess(for: .audio) { granted in
                    DispatchQueue.main.async {
                        guard granted else {
                            failed("Allow the microphone in System Settings.")
                            return
                        }
                        self.begin(update: update, failed: failed)
                    }
                }
            }
        }
    }

    private func begin(update: @escaping (String, Bool) -> Void, failed: @escaping (String) -> Void) {
        guard let recognizer, recognizer.isAvailable, recognizer.supportsOnDeviceRecognition else {
            failed("On-device speech is not available for this language.")
            return
        }
        stop()
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        self.request = request
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            failed("The microphone could not start.")
            return
        }
        task = recognizer.recognitionTask(with: request) { result, error in
            if let result {
                let text = result.bestTranscription.formattedString
                DispatchQueue.main.async { update(text, result.isFinal) }
            } else if error != nil {
                DispatchQueue.main.async { failed("Speech recognition stopped.") }
            }
        }
    }

    func stop() {
        engine.inputNode.removeTap(onBus: 0)
        if engine.isRunning { engine.stop() }
        request?.endAudio()
        task?.cancel()
        request = nil
        task = nil
    }
}

enum DashboardProcess {
    static let shared = Runner()

    final class Runner {
        private var process: Process?

        func ensureRunning() -> Int {
            if let port = findOurs() { return port }
            guard let python = findPython() else {
                alert("Python 3.11 or later is required",
                      "macOS /usr/bin/python3 is 3.9. Install Python 3.11+ or uv, then open the app again.")
                return 8766
            }
            let root = Bundle.main.resourceURL!.appendingPathComponent("dashboard/server.py")
            let src = Bundle.main.resourceURL!.appendingPathComponent("src")
            let task = Process()
            task.executableURL = URL(fileURLWithPath: python)
            task.arguments = [root.path]
            var env = ProcessInfo.processInfo.environment
            let home = NSHomeDirectory()
            env["PATH"] = "\(home)/.local/bin:/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
            env["PYTHONPATH"] = src.path
            task.environment = env
            task.standardOutput = FileHandle.nullDevice
            FileManager.default.createFile(atPath: "/tmp/freefall-routing-dashboard.log", contents: nil)
            task.standardError = FileHandle(forWritingAtPath: "/tmp/freefall-routing-dashboard.log")
                ?? FileHandle.nullDevice
            try? task.run()
            process = task
            for _ in 0..<20 {
                if let port = findOurs() { return port }
                Thread.sleep(forTimeInterval: 0.25)
            }
            alert("Routing Dashboard did not start", "See /tmp/freefall-routing-dashboard.log.")
            return 8766
        }

        private func findOurs() -> Int? {
            let preferred = Int(ProcessInfo.processInfo.environment["FREEFALL_DASHBOARD_PORT"] ?? "8766") ?? 8766
            for port in preferred..<(preferred + 10) {
                if isOurs(port) { return port }
            }
            return nil
        }

        private func isOurs(_ port: Int) -> Bool {
            guard let url = URL(string: "http://127.0.0.1:\(port)/api/status") else { return false }
            let sem = DispatchSemaphore(value: 0)
            var ok = false
            var request = URLRequest(url: url, timeoutInterval: 0.5)
            request.httpMethod = "GET"
            URLSession.shared.dataTask(with: request) { data, _, _ in
                if let data,
                   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                   obj["app"] as? String == "freefall-routing-dashboard" {
                    ok = true
                }
                sem.signal()
            }.resume()
            _ = sem.wait(timeout: .now() + 0.7)
            return ok
        }

        private func findPython() -> String? {
            let home = NSHomeDirectory()
            var candidates: [String] = []
            for uv in ["\(home)/.local/bin/uv", "/opt/homebrew/bin/uv", "/usr/local/bin/uv"] {
                for version in ["3.12", "3.11"] {
                    if let found = uvFind(uv, version) { candidates.append(found) }
                }
            }
            candidates += [
                "\(home)/.freefall/venv/bin/python",
                "\(home)/freefall/.venv/bin/python",
                "/opt/homebrew/bin/python3.12",
                "/opt/homebrew/bin/python3.11",
                "/usr/local/bin/python3.12",
                "/usr/local/bin/python3.11",
                "\(home)/.local/bin/python3.12",
                "\(home)/.local/bin/python3.11",
            ]
            return candidates.first(where: pythonOK)
        }

        private func uvFind(_ uv: String, _ version: String) -> String? {
            guard FileManager.default.isExecutableFile(atPath: uv) else { return nil }
            let task = Process()
            task.executableURL = URL(fileURLWithPath: uv)
            task.arguments = ["python", "find", version]
            let pipe = Pipe()
            task.standardOutput = pipe
            task.standardError = FileHandle.nullDevice
            try? task.run()
            task.waitUntilExit()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            let path = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
            return (path?.isEmpty == false) ? path : nil
        }

        private func pythonOK(_ path: String) -> Bool {
            guard FileManager.default.isExecutableFile(atPath: path) else { return false }
            let task = Process()
            task.executableURL = URL(fileURLWithPath: path)
            task.arguments = ["-c", "import sys, tomllib; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"]
            task.standardOutput = FileHandle.nullDevice
            task.standardError = FileHandle.nullDevice
            try? task.run()
            task.waitUntilExit()
            return task.terminationStatus == 0
        }

        private func alert(_ title: String, _ message: String) {
            let alert = NSAlert()
            alert.messageText = title
            alert.informativeText = message
            alert.runModal()
        }
    }
}

struct OverlayView: View {
    @ObservedObject var model: OverlayModel

    var body: some View {
        VStack(alignment: .trailing, spacing: 8) {
            if !model.reply.isEmpty || !model.error.isEmpty {
                replyCard
            }
            pill
        }
        .padding(10)
    }

    private var pill: some View {
        HStack(spacing: 10) {
            TextField(model.placeholder, text: $model.prompt)
                .textFieldStyle(.plain)
                .font(.system(size: 16, weight: .medium))
                .foregroundStyle(Color.white.opacity(0.92))
                .onSubmit { model.submit() }
            Button(action: model.toggleMic) {
                ZStack {
                    Circle()
                        .fill(micFill)
                        .frame(width: 34, height: 34)
                    Image(systemName: model.mic == .listening ? "mic.fill" : "mic")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(Color.white.opacity(0.92))
                }
            }
            .buttonStyle(.plain)
            .help(model.mic == .listening ? "Stop listening" : "Speak")
        }
        .padding(.leading, 18)
        .padding(.trailing, 8)
        .padding(.vertical, 8)
        .frame(width: 340, height: 52)
        .background(
            Capsule(style: .continuous)
                .fill(.ultraThinMaterial)
                .overlay(Capsule(style: .continuous).fill(Color(red: 0.18, green: 0.22, blue: 0.30).opacity(0.72)))
                .overlay(Capsule(style: .continuous).stroke(Color.white.opacity(0.14), lineWidth: 1))
                .shadow(color: .black.opacity(0.28), radius: 16, y: 6)
        )
    }

    private var micFill: Color {
        switch model.mic {
        case .idle: return Color.white.opacity(0.10)
        case .listening: return Color.red.opacity(0.72)
        case .thinking: return Color.white.opacity(0.22)
        }
    }

    private var replyCard: some View {
        Text(model.error.isEmpty ? model.reply : model.error)
            .font(.system(size: 13))
            .foregroundStyle(Color.white.opacity(0.9))
            .frame(width: 320, alignment: .leading)
            .padding(12)
            .background(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .fill(Color(red: 0.14, green: 0.17, blue: 0.24).opacity(0.92))
            )
    }
}

final class OverlayPanel: NSPanel {
    init(model: OverlayModel) {
        super.init(contentRect: NSRect(x: 0, y: 0, width: 360, height: 80),
                   styleMask: [.borderless, .nonactivatingPanel],
                   backing: .buffered, defer: false)
        isFloatingPanel = true
        level = .statusBar
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        isMovableByWindowBackground = true
        hidesOnDeactivate = false
        let host = NSHostingView(rootView: OverlayView(model: model))
        host.frame = NSRect(x: 0, y: 0, width: 360, height: 80)
        contentView = host
        snapToCorner()
    }

    override var canBecomeKey: Bool { true }

    func snapToCorner() {
        guard let screen = screen ?? NSScreen.main else { return }
        let visible = screen.visibleFrame
        let size = frame.size
        let margin: CGFloat = 18
        let corners = [
            NSPoint(x: visible.minX + margin, y: visible.minY + margin),
            NSPoint(x: visible.maxX - size.width - margin, y: visible.minY + margin),
            NSPoint(x: visible.minX + margin, y: visible.maxY - size.height - margin),
            NSPoint(x: visible.maxX - size.width - margin, y: visible.maxY - size.height - margin),
        ]
        let origin = frame.origin
        let nearest = corners.min { a, b in
            hypot(a.x - origin.x, a.y - origin.y) < hypot(b.x - origin.x, b.y - origin.y)
        } ?? corners[1]
        setFrameOrigin(nearest)
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let model = OverlayModel()
    var panel: OverlayPanel?
    var statusItem: NSStatusItem?
    var statusWindow: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        model.startServer()
        let panel = OverlayPanel(model: model)
        panel.delegate = self
        panel.orderFrontRegardless()
        self.panel = panel
        installStatusItem()
    }

    func windowDidMove(_ notification: Notification) {
        if NSEvent.pressedMouseButtons == 0 {
            panel?.snapToCorner()
        }
    }

    func windowDidEndLiveResize(_ notification: Notification) {
        panel?.snapToCorner()
    }

    func installStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.title = "●"
        item.button?.toolTip = "Routing status"
        item.button?.target = self
        item.button?.action = #selector(toggleStatus)
        statusItem = item
    }

    @objc func toggleStatus() {
        if let statusWindow, statusWindow.isVisible {
            statusWindow.orderOut(nil)
            return
        }
        model.refreshStatus()
        let view = StatusView(model: model)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 360, height: 220),
                              styleMask: [.titled, .closable],
                              backing: .buffered, defer: false)
        window.title = "Routing"
        window.contentView = NSHostingView(rootView: view)
        window.level = .floating
        window.center()
        window.makeKeyAndOrderFront(nil)
        statusWindow = window
    }
}

struct StatusView: View {
    @ObservedObject var model: OverlayModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Planner").font(.caption).foregroundStyle(.secondary)
            Text(model.statusLine).font(.title3)
            Text("ChatGPT is tried first, then Claude. Speech stays on this Mac. Keys are never shown.")
                .font(.callout)
                .foregroundStyle(.secondary)
            Spacer()
        }
        .padding(16)
        .frame(width: 360, height: 220, alignment: .topLeading)
    }
}

@main
enum RoutingDashboardApp {
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
