import CoreGraphics
import Foundation

/// Placement of the floating Control computer bar.
///
/// The bar can be dragged anywhere on screen. Its last origin is saved and
/// restored on the next launch. If that point is off every current display
/// (a resolution change, or a display that was unplugged), the origin is
/// moved the least distance that puts the bar fully inside a visible frame.
public enum CornerBar {
    public static let expanded = CGSize(width: 368, height: 52)
    public static let chip = CGSize(width: 44, height: 44)
    public static let margin: CGFloat = 18

    public static func size(minimized: Bool) -> CGSize {
        minimized ? chip : expanded
    }

    /// Bottom-right of `visible`, inset by `margin`.
    public static func defaultOrigin(size: CGSize, visible: CGRect, margin: CGFloat = margin) -> CGPoint {
        CGPoint(x: visible.maxX - size.width - margin, y: visible.minY + margin)
    }

    /// `saved` if it still lands on a display, otherwise the default corner
    /// of `fallback`. The result is clamped so the whole bar stays inside
    /// the display it lands on.
    public static func origin(saved: CGPoint?, size: CGSize, screens: [CGRect], fallback: CGRect) -> CGPoint {
        let visible = screen(containing: saved, screens: screens) ?? fallback
        let raw = saved ?? defaultOrigin(size: size, visible: visible)
        return CommandBox.clamped(CGRect(origin: raw, size: size), to: visible).origin
    }

    /// The visible frame that contains `point`. A point on an edge counts.
    /// Nil when `point` is nil or outside every frame.
    public static func screen(containing point: CGPoint?, screens: [CGRect]) -> CGRect? {
        guard let point else { return nil }
        return screens.first { v in
            point.x >= v.minX && point.x <= v.maxX && point.y >= v.minY && point.y <= v.maxY
        }
    }
}
