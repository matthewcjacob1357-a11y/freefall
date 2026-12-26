import Foundation
import FreefallClient
import FreefallCore
import SwiftUI

struct ClaudeLaunch: Equatable {
    var claude: String
    var env: [String: String]
    var home: String
}

/// "Use my Claude plan" for Settings and onboarding. Off by default: it is
/// on only while the provider is Claude plan, which the user picks.
extension AppState {
    var useClaudePlan: Bool { provider == ClaudePlan.providerName }

    func setUseClaudePlan(_ on: Bool) {
        guard on != useClaudePlan else { return }
        if on {
            defaults.set(provider, forKey: "providerBeforeClaude")
            defaults.set(model, forKey: "modelBeforeClaude")
            provider = ClaudePlan.providerName
            model = BrainLaunch.provider(named: provider).defaultModel
        } else {
            let before = defaults.string(forKey: "providerBeforeClaude")
            provider = ModelChoice.providerAfterClaudeOff(previous: before)
            model = (provider == before ? defaults.string(forKey: "modelBeforeClaude") : nil)
                ?? ModelChoice.preselectedModel(provider: provider)
        }
        brainSettingsChanged()
    }

    func checkClaudePlan(then done: (() -> Void)? = nil) {
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let result: ClaudePlan.SignIn
            if let launch = Self.claudeLaunch() {
                result = Self.claudeAuthStatus(launch.claude, env: launch.env, home: launch.home)
            } else {
                result = .missing
            }
            DispatchQueue.main.async {
                self?.claudeSignIn = result
                done?()
            }
        }
    }

    static func claudeLaunch() -> ClaudeLaunch? {
        let env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let nvm = (try? FileManager.default.contentsOfDirectory(atPath: home + "/.nvm/versions/node"))?
            .map { "\(home)/.nvm/versions/node/\($0)/bin" } ?? []
        guard let claude = ClaudePlan.find(path: env["PATH"], home: home, explicit: env["FREEFALL_CLAUDE_BIN"],
                                           nvmBins: nvm, isTrusted: { ChatGPTPlan.trustedExecutable($0) }) else { return nil }
        var child = ChatGPTPlan.childEnvironment(env, codex: claude, home: home, nvmBins: nvm)
        if let dir = env["CLAUDE_CONFIG_DIR"] { child["CLAUDE_CONFIG_DIR"] = dir }
        return ClaudeLaunch(claude: claude, env: child, home: home)
    }

    func signInToClaude() {
        if case .waiting = claudeSigningIn { return }
        guard let launch = findClaude() else {
            claudeSignIn = .missing
            claudeSigningIn = .failed("The Claude Code CLI is not installed. Install it (code.claude.com/docs), then sign in here.")
            return
        }
        claudeSigningIn = .waiting(page: nil)
        var cancelled = false
        var loginEnded = false
        var abandoned = false
        let cancel = runClaudeLogin(launch, { [weak self] page in
            guard let self, case .waiting = self.claudeSigningIn else { return }
            self.claudeSigningIn = .waiting(page: page)
        }, { [weak self] exitCode, timedOut in
            loginEnded = true
            guard let self, !abandoned else { return }
            self.checkClaudeSignIn {
                guard !abandoned else { return }
                self.cancelClaudeSignIn = nil
                let after = self.claudeSignIn
                if let why = ClaudePlan.signInFailure(exitCode: exitCode, timedOut: timedOut, cancelled: cancelled, after: after) {
                    self.claudeSigningIn = .failed(why)
                    return
                }
                self.claudeSigningIn = .idle
                self.useNewClaudeSignIn()
            }
        })
        guard case .waiting = claudeSigningIn else { return }
        cancelClaudeSignIn = { [weak self] in
            cancelled = true
            guard loginEnded else { cancel(); return }
            abandoned = true
            self?.cancelClaudeSignIn = nil
            self?.claudeSigningIn = .failed("Sign-in cancelled.")
        }
    }

    func useNewClaudeSignIn() {
        if !agentAccounts.isEmpty { agentAccounts[.claude] = .signedIn }
        if !useClaudePlan {
            setUseClaudePlan(true)
        } else if brainIsRunning() {
            restartBrainForNewSignIn()
        }
    }

    static func claudeLogin(_ launch: ClaudeLaunch, page: @escaping (URL) -> Void,
                            done: @escaping (Int32?, Bool) -> Void) -> () -> Void {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: launch.claude)
        p.arguments = ClaudePlan.signInArguments
        p.environment = launch.env
        p.currentDirectoryURL = URL(fileURLWithPath: launch.home)
        p.standardInput = FileHandle.nullDevice
        let out = Pipe()
        p.standardOutput = out
        p.standardError = out
        let state = ClaudeLoginOutput()
        out.fileHandleForReading.readabilityHandler = { h in
            let chunk = PipeRead.available(h)
            guard !chunk.isEmpty, let url = state.add(chunk) else { return }
            DispatchQueue.main.async { page(url) }
        }
        let timer = DispatchWorkItem { [weak p] in
            guard let p, p.isRunning else { return }
            state.markTimedOut()
            AppState.stop(p)
        }
        p.terminationHandler = { proc in
            timer.cancel()
            out.fileHandleForReading.readabilityHandler = nil
            let url = state.add(AppState.readAvailable(out.fileHandleForReading), last: true)
            try? out.fileHandleForReading.close()
            let code = proc.terminationStatus
            let timedOut = state.timedOut
            DispatchQueue.main.async {
                if let url { page(url) }
                done(code, timedOut)
            }
        }
        do {
            try p.run()
        } catch {
            out.fileHandleForReading.readabilityHandler = nil
            try? out.fileHandleForReading.close()
            DispatchQueue.main.async { done(nil, false) }
            return {}
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + ClaudePlan.signInTimeout, execute: timer)
        return { AppState.stop(p) }
    }

    private static func claudeAuthStatus(_ claude: String, env: [String: String], home: String) -> ClaudePlan.SignIn {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: claude)
        p.arguments = ["auth", "status"]
        p.environment = env
        p.currentDirectoryURL = URL(fileURLWithPath: home)
        let out = Pipe()
        p.standardOutput = out
        p.standardError = out
        p.standardInput = FileHandle.nullDevice
        do { try p.run() } catch { return .unknown }
        let deadline = Date().addingTimeInterval(10)
        while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        if p.isRunning { stop(p); return .unknown }
        let text = String(decoding: out.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        return ClaudePlan.classify(exitCode: p.terminationStatus, output: text)
    }
}

struct ClaudePlanRow: View {
    @ObservedObject var state: AppState

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Toggle(isOn: Binding(get: { state.useClaudePlan }, set: { state.setUseClaudePlan($0) })) {
                Text("Use my Claude plan")
            }
            .disabled(!state.useClaudePlan && !state.claudeSignIn.usable)
            .accessibilityHint(ClaudePlan.explainer)
            Text(ClaudePlan.explainer).font(T.callout).foregroundStyle(P.ink2)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 6) {
                Image(systemName: state.claudeSignIn.usable ? "checkmark.circle.fill" : "info.circle")
                    .foregroundStyle(state.claudeSignIn.usable ? P.landed : P.ink3).font(.system(size: 11))
                Text(state.claudeSignIn.summary).font(T.caption).foregroundStyle(P.ink3)
                Button("Check again") { state.checkClaudePlan() }.buttonStyle(LinkButton())
            }
            ClaudeSignInControls(state: state)
        }
        .onAppear { if state.claudeSignIn == .unchecked { state.checkClaudePlan() } }
    }
}

struct ClaudeSignInControls: View {
    @ObservedObject var state: AppState

    var body: some View {
        switch state.claudeSigningIn {
        case .waiting(let page):
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Finish signing in on the page Claude Code opened in your browser.").font(T.callout).foregroundStyle(P.ink2)
                    Button("Cancel") { state.cancelClaudeSignIn?() }.buttonStyle(LinkButton())
                }
                if let page {
                    Button("No page opened? Open the sign-in page") { NSWorkspace.shared.open(page) }
                        .buttonStyle(LinkButton())
                        .help(page.absoluteString)
                }
            }
        case .failed(let why):
            HStack(spacing: 8) {
                Text(why).font(T.callout).foregroundStyle(P.cutaway).fixedSize(horizontal: false, vertical: true)
                if state.claudeSignIn != .missing {
                    Button("Try again") { state.signInToClaude() }.buttonStyle(LinkButton())
                }
            }
        case .idle:
            if state.claudeSignIn.canSignIn {
                Button("Sign in with Claude") { state.signInToClaude() }
                    .buttonStyle(SecondaryButton())
                    .help("Runs claude auth login for you, then switches Freefall to your Claude plan. Claude Code opens its sign-in page and keeps its own sign-in; Freefall never sees it.")
            }
        }
    }
}

final class ClaudeLoginOutput: @unchecked Sendable {
    private let lock = NSLock()
    private var seen = ""
    private var offered = false
    private var didTimeOut = false

    func add(_ chunk: Data, last: Bool = false) -> URL? {
        lock.lock()
        defer { lock.unlock() }
        guard !offered else { return nil }
        seen = String((seen + String(decoding: chunk, as: UTF8.self)).suffix(8 * 1024))
        let lines = last ? Substring(seen) : seen[..<(seen.lastIndex(where: \.isNewline) ?? seen.startIndex)]
        guard let url = ClaudePlan.signInPage(in: String(lines)) else { return nil }
        offered = true
        seen = ""
        return url
    }

    func markTimedOut() {
        lock.lock()
        didTimeOut = true
        lock.unlock()
    }

    var timedOut: Bool {
        lock.lock()
        defer { lock.unlock() }
        return didTimeOut
    }
}
