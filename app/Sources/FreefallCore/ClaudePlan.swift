import Foundation

/// "Use my Claude plan": the brain plans through the Claude Code CLI the user
/// installed and signed in with (`claude auth login`). Pure logic here, so it
/// is testable: where to look for `claude`, and how to read `claude auth status`.
///
/// Freefall never installs or downloads Claude Code, and never opens the
/// Claude credential files: it only runs the CLI. The status output is
/// reduced to a category and thrown away.
public enum ClaudePlan {
    public static let providerName = "Claude plan"

    public static let explainer =
        "Plans with your Claude plan through the Claude Code CLI you signed in with. No API key; Freefall only runs the CLI and never reads your Claude sign-in. Anthropic's terms restrict how other apps may use a Claude plan; check those terms before you turn this on. Screenshots and the task go to Anthropic through that CLI."

    public enum SignIn: Equatable, Sendable {
        case unchecked, missing, plan, apiKey, signedOut, unknown

        public var summary: String {
            switch self {
            case .unchecked: return "Checking for the Claude Code CLI"
            case .missing: return "Claude Code CLI not found. Install it, then run claude auth login in Terminal."
            case .plan: return "Claude Code CLI found, signed in with a Claude plan."
            case .apiKey: return "Claude Code is signed in with an API key, not a Claude plan. Sign in with your Claude plan to use it."
            case .signedOut: return "Claude Code CLI found but not signed in. Sign in with Claude to use the plan."
            case .unknown: return "Claude Code CLI found; could not tell if it is signed in."
            }
        }

        public var usable: Bool { self == .plan }

        public var canSignIn: Bool { [.signedOut, .apiKey, .unknown].contains(self) }
    }

    public static let signInArguments = ["auth", "login"]
    public static let signInTimeout: TimeInterval = 180

    public enum SignInProgress: Equatable, Sendable {
        case idle
        case waiting(page: URL?)
        case failed(String)
    }

    /// The sign-in link `claude auth login` printed, only when it is Anthropic's
    /// own page over HTTPS.
    public static func signInPage(in output: String) -> URL? {
        for word in output.split(whereSeparator: { $0.isWhitespace || $0 == "\"" || $0 == "'" || $0 == "<" || $0 == ">" }) {
            guard word.hasPrefix("https://"),
                  let url = URL(string: String(word).trimmingCharacters(in: CharacterSet(charactersIn: ".,;)"))),
                  url.scheme == "https", url.user == nil, url.port == nil,
                  let host = url.host?.lowercased()
            else { continue }
            if host == "claude.ai" || host.hasSuffix(".claude.ai") || host == "anthropic.com" || host.hasSuffix(".anthropic.com") {
                return url
            }
        }
        return nil
    }

    public static func signInFailure(exitCode: Int32?, timedOut: Bool, cancelled: Bool, after: SignIn) -> String? {
        if after.usable { return nil }
        if cancelled { return "Sign-in cancelled." }
        if timedOut { return "Sign-in took longer than 3 minutes, so it stopped. Try again." }
        if after == .apiKey { return "Claude Code is still signed in with an API key. Sign in with your Claude plan on the page." }
        if let exitCode, exitCode != 0 { return "Claude Code could not finish signing in (exit \(exitCode)). Try again." }
        return "Claude Code did not report a Claude plan sign-in. Try again."
    }

    public static func candidateDirectories(home: String, nvmBins: [String] = []) -> [String] {
        ChatGPTPlan.candidateDirectories(home: home, nvmBins: nvmBins) + ["\(home)/.claude/local"]
    }

    public static func find(path: String?, home: String, explicit: String? = nil, nvmBins: [String] = [],
                            cwd: String? = FileManager.default.currentDirectoryPath,
                            isTrusted: (String) -> Bool) -> String? {
        if let explicit, !explicit.trimmingCharacters(in: .whitespaces).isEmpty {
            let p = (explicit as NSString).expandingTildeInPath
            return p.hasPrefix("/") && isTrusted(p) ? p : nil
        }
        var seen = Set<String>()
        for dir in candidateDirectories(home: home, nvmBins: nvmBins)
            + ChatGPTPlan.pathDirectories(ChatGPTPlan.guiSearchPath(home: home, path: path), cwd: cwd)
        where dir.hasPrefix("/") && seen.insert(dir).inserted {
            let candidate = (dir as NSString).appendingPathComponent("claude")
            if isTrusted(candidate) { return candidate }
        }
        return nil
    }

    /// `claude auth status` JSON -> a category. The text itself is never kept.
    public static func classify(exitCode: Int32, output: String) -> SignIn {
        guard let start = output.firstIndex(of: "{"), let end = output.lastIndex(of: "}"),
              let data = String(output[start...end]).data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let loggedIn = obj["loggedIn"] as? Bool
        else { return exitCode != 0 ? .signedOut : .unknown }
        if !loggedIn { return .signedOut }
        let method = (obj["authMethod"] as? String ?? "").lowercased()
        if method == "api_key" || method == "api_key_helper" { return .apiKey }
        if method == "claude.ai" || method == "oauth_token" || method.isEmpty { return .plan }
        if method == "none" { return .signedOut }
        return .unknown
    }
}
