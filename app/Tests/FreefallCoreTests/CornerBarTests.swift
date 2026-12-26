import CoreGraphics
import Testing
@testable import FreefallCore

private let visible = CGRect(x: 0, y: 0, width: 1512, height: 950)

@Test func cornerBarDefaultsToTheBottomRight() {
    let size = CornerBar.expanded
    let o = CornerBar.origin(saved: nil, size: size, screens: [visible], fallback: visible)
    #expect(o == CGPoint(x: 1512 - size.width - 18, y: 18))
}

@Test func cornerBarKeepsASavedOriginThatStillFits() {
    let saved = CGPoint(x: 120, y: 200)
    let o = CornerBar.origin(saved: saved, size: CornerBar.expanded, screens: [visible], fallback: visible)
    #expect(o == saved)
}

@Test func cornerBarClampsASavedOriginAfterTheScreenShrinks() {
    let saved = CGPoint(x: 1400, y: 900)
    let small = CGRect(x: 0, y: 0, width: 800, height: 500)
    let size = CornerBar.expanded
    let o = CornerBar.origin(saved: saved, size: size, screens: [small], fallback: small)
    #expect(o.x == small.maxX - size.width)
    #expect(o.y == small.maxY - size.height)
    #expect(small.contains(CGRect(origin: o, size: size)))
}

@Test func cornerBarChipUsesTheSameSavedOrigin() {
    let saved = CGPoint(x: 40, y: 60)
    let o = CornerBar.origin(saved: saved, size: CornerBar.chip, screens: [visible], fallback: visible)
    #expect(o == saved)
}
