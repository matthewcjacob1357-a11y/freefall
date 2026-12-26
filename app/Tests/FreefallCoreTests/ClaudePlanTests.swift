import Foundation
import Testing
@testable import FreefallCore

@Suite struct ClaudePlanTests {
    @Test func providerNeedsNoKey() {
        let p = BrainLaunch.provider(named: ClaudePlan.providerName)
        #expect(p.vendor == "claude-plan" && p.keyAccount == nil && !p.scripted)
        #expect(BrainLaunch.spec(provider: p.name, model: "") == "claude-plan:default")
    }

    @Test func classifyKeepsOnlyACategory() {
        #expect(ClaudePlan.classify(exitCode: 0, output: #"{"loggedIn": true, "authMethod": "claude.ai"}"#) == .plan)
        #expect(ClaudePlan.classify(exitCode: 0, output: #"{"loggedIn": true, "authMethod": "api_key"}"#) == .apiKey)
        #expect(ClaudePlan.classify(exitCode: 1, output: #"{"loggedIn": false}"#) == .signedOut)
        #expect(ClaudePlan.SignIn.plan.usable && !ClaudePlan.SignIn.apiKey.usable)
        #expect(ClaudePlan.explainer.contains("never reads your Claude sign-in"))
        #expect(ClaudePlan.explainer.contains("Anthropic"))
    }

    @Test func signInPageMustBeAnthropicHTTPS() {
        #expect(ClaudePlan.signInPage(in: "Open https://claude.ai/login")?.host == "claude.ai")
        #expect(ClaudePlan.signInPage(in: "https://evil.example/https://claude.ai/") == nil)
        #expect(ClaudePlan.signInPage(in: "http://claude.ai/login") == nil)
    }

    @Test func findLooksInUsualFolders() {
        let home = "/h"
        let present: Set<String> = ["/h/.local/bin/claude"]
        #expect(ClaudePlan.find(path: "/usr/bin:/bin", home: home, cwd: "/w", isTrusted: present.contains) == "/h/.local/bin/claude")
        #expect(ClaudePlan.find(path: nil, home: home, explicit: "claude", cwd: "/w", isTrusted: { _ in true }) == nil)
    }
}
