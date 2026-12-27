// mirror_helper: native capture, OCR, toggle detection and input for iPhone Mirroring.
// Every subcommand prints exactly one JSON object to stdout.

import Cocoa
import CoreGraphics
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers
import Vision

let appName = "iPhone Mirroring"
let bundleID = "com.apple.ScreenContinuity"
let startTime = DispatchTime.now()

func elapsedMs() -> Double {
    Double(DispatchTime.now().uptimeNanoseconds - startTime.uptimeNanoseconds) / 1_000_000
}

struct HelperError: Error, CustomStringConvertible {
    let description: String
    init(_ description: String) { self.description = description }
}

func emit(_ object: [String: Any]) {
    let data =
        (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]))
        ?? Data(#"{"ok":false,"error":"JSON encoding failed"}"#.utf8)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
}

func decimal(_ value: Double, places: Int = 4) -> NSDecimalNumber {
    NSDecimalNumber(string: String(format: "%.*f", places, value))
}

// MARK: - Window and activation

struct MirrorWindow {
    let id: CGWindowID
    let bounds: CGRect
    let onScreen: Bool
}

func findWindow() -> MirrorWindow? {
    let options: CGWindowListOption = [.optionAll, .excludeDesktopElements]
    guard let list = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]]
    else { return nil }
    let candidates: [MirrorWindow] = list.compactMap { info in
        guard info[kCGWindowOwnerName as String] as? String == appName,
            (info[kCGWindowLayer as String] as? Int) == 0,
            let id = info[kCGWindowNumber as String] as? Int,
            let dict = info[kCGWindowBounds as String] as? NSDictionary,
            let bounds = CGRect(dictionaryRepresentation: dict),
            bounds.height > 200
        else { return nil }
        let onScreen = info[kCGWindowIsOnscreen as String] as? Bool ?? false
        return MirrorWindow(id: CGWindowID(id), bounds: bounds, onScreen: onScreen)
    }
    // Prefer visible windows, then the largest one.
    return candidates.max { a, b in
        if a.onScreen != b.onScreen { return b.onScreen }
        return a.bounds.width * a.bounds.height < b.bounds.width * b.bounds.height
    }
}

func isFrontmost() -> Bool {
    guard let app = NSWorkspace.shared.frontmostApplication else { return false }
    return app.bundleIdentifier == bundleID || app.localizedName == appName
}

/// Runs the run loop so NSWorkspace state refreshes while waiting.
func pump(_ seconds: Double) {
    RunLoop.current.run(until: Date(timeIntervalSinceNow: seconds))
}

func waitForFrontmost(_ timeout: Double) -> Bool {
    let deadline = Date(timeIntervalSinceNow: timeout)
    while !isFrontmost() {
        if Date() >= deadline { return false }
        pump(0.01)
    }
    return true
}

func activateMirroring() throws {
    if isFrontmost() { return }
    let app =
        NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first
        ?? NSWorkspace.shared.runningApplications.first { $0.localizedName == appName }
    guard let app else { throw HelperError("iPhone Mirroring is not running") }
    app.activate(options: [])
    if waitForFrontmost(0.15) {
        pump(0.08)
        return
    }
    // Cooperative activation can ignore a background CLI; LaunchServices does not.
    let open = Process()
    open.executableURL = URL(fileURLWithPath: "/usr/bin/open")
    open.arguments = ["-b", bundleID]
    try open.run()
    open.waitUntilExit()
    // Fail closed: input must never land in another application.
    guard waitForFrontmost(1.0) else {
        throw HelperError("could not bring iPhone Mirroring to the front")
    }
    pump(0.08)
}

/// Activates the app and returns its on-screen window, ready for input.
func prepareInput() throws -> MirrorWindow {
    guard CGPreflightPostEventAccess() else {
        throw HelperError("Accessibility permission is required to post input events")
    }
    try activateMirroring()
    guard let window = findWindow(), window.onScreen else {
        throw HelperError("iPhone Mirroring window not found on screen")
    }
    return window
}

// MARK: - Input

let eventSource = CGEventSource(stateID: .hidSystemState)

func postMouse(_ type: CGEventType, _ point: CGPoint) throws {
    guard
        let event = CGEvent(
            mouseEventSource: eventSource, mouseType: type, mouseCursorPosition: point,
            mouseButton: .left)
    else { throw HelperError("could not create mouse event") }
    event.post(tap: .cghidEventTap)
}

func postKey(_ code: CGKeyCode, flags: CGEventFlags) throws {
    for down in [true, false] {
        guard let event = CGEvent(keyboardEventSource: eventSource, virtualKey: code, keyDown: down)
        else { throw HelperError("could not create keyboard event") }
        event.flags = flags
        event.post(tap: .cghidEventTap)
        usleep(20_000)
    }
}

func screenPoint(_ window: MirrorWindow, _ x: Double, _ y: Double) -> CGPoint {
    // Keep the far edge inside the window.
    CGPoint(
        x: window.bounds.minX + min(x * window.bounds.width, window.bounds.width - 1),
        y: window.bounds.minY + min(y * window.bounds.height, window.bounds.height - 1))
}

func tap(_ x: Double, _ y: Double) throws -> CGPoint {
    let point = screenPoint(try prepareInput(), x, y)
    try postMouse(.mouseMoved, point)
    usleep(30_000)
    try postMouse(.leftMouseDown, point)
    usleep(50_000)
    try postMouse(.leftMouseUp, point)
    usleep(20_000)
    return point
}

/// Scrolls at the window centre; negative pixels scroll down (finger moving up).
func scroll(_ window: MirrorWindow, pixels: Int32, steps: Int, stepDelay: useconds_t) throws {
    try postMouse(.mouseMoved, CGPoint(x: window.bounds.midX, y: window.bounds.midY))
    usleep(30_000)
    var sent: Int32 = 0
    for i in 1...steps {
        usleep(stepDelay)
        // Differences of the running total, so rounding never loses distance.
        let total = Int32((Double(pixels) * Double(i) / Double(steps)).rounded())
        guard
            let event = CGEvent(
                scrollWheelEvent2Source: eventSource, units: .pixel, wheelCount: 1,
                wheel1: total - sent, wheel2: 0, wheel3: 0)
        else { throw HelperError("could not create scroll event") }
        event.post(tap: .cghidEventTap)
        sent = total
    }
    usleep(20_000)
}

func swipe(from: (Double, Double), to: (Double, Double), durationMs: Double) throws {
    let window = try prepareInput()
    let steps = max(2, Int((durationMs / 16.7).rounded()))
    let stepDelay = useconds_t(durationMs * 1000 / Double(steps))
    // iPhone Mirroring scrolls on wheel events only; a vertical drag does not move lists.
    if abs(to.1 - from.1) > abs(to.0 - from.0) {
        try scroll(window, pixels: Int32((to.1 - from.1) * window.bounds.height * 1.4),
            steps: steps, stepDelay: stepDelay)
        return
    }
    let start = screenPoint(window, from.0, from.1)
    let end = screenPoint(window, to.0, to.1)
    try postMouse(.mouseMoved, start)
    usleep(30_000)
    try postMouse(.leftMouseDown, start)
    for i in 1...steps {
        usleep(stepDelay)
        let t = Double(i) / Double(steps)
        try postMouse(
            .leftMouseDragged,
            CGPoint(x: start.x + (end.x - start.x) * t, y: start.y + (end.y - start.y) * t))
    }
    try postMouse(.leftMouseUp, end)
    usleep(20_000)
}

// MARK: - Image helpers

struct Pixels {
    let width: Int
    let height: Int
    let data: [UInt8]

    init?(_ image: CGImage) {
        let w = image.width
        let h = image.height
        var buffer = [UInt8](repeating: 0, count: w * h * 4)
        let drawn = buffer.withUnsafeMutableBytes { raw -> Bool in
            guard let space = CGColorSpace(name: CGColorSpace.sRGB),
                let context = CGContext(
                    data: raw.baseAddress, width: w, height: h, bitsPerComponent: 8,
                    bytesPerRow: w * 4, space: space,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
            else { return false }
            context.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
            return true
        }
        guard drawn else { return nil }
        width = w
        height = h
        data = buffer
    }

    /// Top-left origin, components in 0...1.
    func rgb(_ x: Int, _ y: Int) -> (r: Double, g: Double, b: Double) {
        let i = (y * width + x) * 4
        return (Double(data[i]) / 255, Double(data[i + 1]) / 255, Double(data[i + 2]) / 255)
    }
}

func hsv(_ c: (r: Double, g: Double, b: Double)) -> (h: Double, s: Double, v: Double) {
    let maxC = max(c.r, c.g, c.b)
    let delta = maxC - min(c.r, c.g, c.b)
    var h = 0.0
    if delta > 0 {
        if maxC == c.r {
            h = (c.g - c.b) / delta
        } else if maxC == c.g {
            h = (c.b - c.r) / delta + 2
        } else {
            h = (c.r - c.g) / delta + 4
        }
        h *= 60
        if h < 0 { h += 360 }
    }
    return (h, maxC > 0 ? delta / maxC : 0, maxC)
}

func luminance(_ c: (r: Double, g: Double, b: Double)) -> Double {
    0.299 * c.r + 0.587 * c.g + 0.114 * c.b
}

/// 64-bit average hash of an 8x8 grayscale downsample.
func averageHash(_ image: CGImage) -> String {
    var buffer = [UInt8](repeating: 0, count: 64)
    buffer.withUnsafeMutableBytes { raw in
        guard
            let context = CGContext(
                data: raw.baseAddress, width: 8, height: 8, bitsPerComponent: 8, bytesPerRow: 8,
                space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue)
        else { return }
        context.interpolationQuality = .medium
        context.draw(image, in: CGRect(x: 0, y: 0, width: 8, height: 8))
    }
    let mean = buffer.reduce(0) { $0 + Int($1) } / 64
    var hash: UInt64 = 0
    for (i, value) in buffer.enumerated() where Int(value) > mean {
        hash |= 1 << UInt64(63 - i)
    }
    return String(format: "%016llx", hash)
}

// MARK: - Toggle detection

struct Box {
    let x, y, w, h: Double
}

/// A connected blob of matching pixels inside the search region (image pixels).
struct Blob {
    var minX, minY, maxX, maxY: Int
    var count = 0
    var inSpecBox = 0
    var width: Int { maxX - minX + 1 }
    var height: Int { maxY - minY + 1 }
}

func blobs(
    xs: ClosedRange<Int>, ys: ClosedRange<Int>, specX: ClosedRange<Int>, specY: ClosedRange<Int>,
    matches: (Int, Int) -> Bool
) -> [Blob] {
    let w = xs.count
    let h = ys.count
    var mask = [Bool](repeating: false, count: w * h)
    for y in 0..<h {
        for x in 0..<w {
            mask[y * w + x] = matches(xs.lowerBound + x, ys.lowerBound + y)
        }
    }
    var result: [Blob] = []
    var stack: [Int] = []
    for seed in 0..<(w * h) where mask[seed] {
        mask[seed] = false
        stack.append(seed)
        var blob = Blob(minX: Int.max, minY: Int.max, maxX: 0, maxY: 0)
        while let index = stack.popLast() {
            let lx = index % w
            let ly = index / w
            let x = xs.lowerBound + lx
            let y = ys.lowerBound + ly
            blob.count += 1
            blob.minX = min(blob.minX, x)
            blob.maxX = max(blob.maxX, x)
            blob.minY = min(blob.minY, y)
            blob.maxY = max(blob.maxY, y)
            if specX.contains(x) && specY.contains(y) { blob.inSpecBox += 1 }
            if lx > 0 && mask[index - 1] {
                mask[index - 1] = false
                stack.append(index - 1)
            }
            if lx < w - 1 && mask[index + 1] {
                mask[index + 1] = false
                stack.append(index + 1)
            }
            if ly > 0 && mask[index - w] {
                mask[index - w] = false
                stack.append(index - w)
            }
            if ly < h - 1 && mask[index + w] {
                mask[index + w] = false
                stack.append(index + w)
            }
        }
        result.append(blob)
    }
    return result
}

/// Returns "ON", "OFF", "UNKNOWN" (possibly a switch, so unsafe to tap) or nil (no switch).
func detectToggle(_ pixels: Pixels, row: Box) -> String? {
    let W = Double(pixels.width)
    let H = Double(pixels.height)
    let rowH = row.h * H
    let centerY = (row.y + row.h / 2) * H

    func clampX(_ v: Double) -> Int { max(0, min(pixels.width - 1, Int(v))) }
    func clampY(_ v: Double) -> Int { max(0, min(pixels.height - 1, Int(v))) }

    let specX = clampX(0.76 * W)...clampX(0.95 * W)
    let specY = clampY(centerY - rowH * 0.65)...clampY(centerY + rowH * 0.65)
    // Wider than the spec box so a whole pill is visible for the shape check.
    let xs = clampX(0.68 * W)...clampX(0.955 * W)
    let reach = rowH * 0.9 + 0.07 * W
    let ys = clampY(centerY - reach)...clampY(centerY + reach)
    let specArea = Double(specX.count * specY.count)
    guard specArea > 0 else { return nil }

    // Row background: median luminance colour of the strip right of where a switch sits.
    var strip: [(r: Double, g: Double, b: Double)] = []
    for y in specY {
        for x in clampX(0.932 * W)...clampX(0.95 * W) { strip.append(pixels.rgb(x, y)) }
    }
    strip.sort { luminance($0) < luminance($1) }
    let background = strip[strip.count / 2]

    func isGreen(_ x: Int, _ y: Int) -> Bool {
        let c = hsv(pixels.rgb(x, y))
        return c.h >= 95 && c.h <= 155 && c.s >= 0.45 && c.v >= 0.45
    }

    func isTrackGrey(_ x: Int, _ y: Int) -> Bool {
        let c = pixels.rgb(x, y)
        let lum = luminance(c)
        guard hsv(c).s <= 0.12, lum >= 0.15, lum <= 0.935 else { return false }
        let contrast = max(
            abs(c.r - background.r), abs(c.g - background.g), abs(c.b - background.b))
        return contrast >= 0.045
    }

    func isPill(_ blob: Blob) -> Bool {
        let width = Double(blob.width)
        let height = Double(blob.height)
        let aspect = width / height
        let fill = Double(blob.count) / (width * height)
        let blobCenter = Double(blob.minY + blob.maxY) / 2
        return width >= 0.09 * W && width <= 0.22 * W
            && height >= 0.048 * W && height <= 0.11 * W
            && aspect >= 1.3 && aspect <= 2.8
            && fill >= 0.3 && fill <= 0.95
            && blob.minX > xs.lowerBound && blob.maxX < xs.upperBound
            && abs(blobCenter - centerY) <= max(rowH * 0.9, 0.03 * W)
            && Double(blob.inSpecBox) / specArea >= 0.18
    }

    /// Horizontal knob position relative to the pill centre (-0.5...0.5), or nil if no knob.
    func knobOffset(_ blob: Blob, trackLuminance: Double) -> Double? {
        var count = 0
        var sumX = 0
        for y in blob.minY...blob.maxY {
            for x in blob.minX...blob.maxX {
                let c = pixels.rgb(x, y)
                if luminance(c) >= trackLuminance + 0.05 && hsv(c).s <= 0.12 {
                    count += 1
                    sumX += x
                }
            }
        }
        guard Double(count) >= 0.2 * Double(blob.width * blob.height) else { return nil }
        let mean = Double(sumX) / Double(count)
        return (mean - Double(blob.minX + blob.maxX) / 2) / Double(blob.width)
    }

    let green = blobs(xs: xs, ys: ys, specX: specX, specY: specY, matches: isGreen)
    if green.contains(where: isPill) { return "ON" }
    // A green cluster that is not a clean pill is ambiguous, not OFF.
    if Double(green.reduce(0) { $0 + $1.inSpecBox }) / specArea >= 0.08 { return "UNKNOWN" }

    for blob in blobs(xs: xs, ys: ys, specX: specX, specY: specY, matches: isTrackGrey)
    where isPill(blob) {
        // The darkest-to-median track colour, sampled from the pill's own grey pixels.
        var lums: [Double] = []
        for y in blob.minY...blob.maxY {
            for x in blob.minX...blob.maxX where isTrackGrey(x, y) {
                lums.append(luminance(pixels.rgb(x, y)))
            }
        }
        lums.sort()
        // An OFF switch has a light knob on its left half; other grey capsules do not.
        if let offset = knobOffset(blob, trackLuminance: lums[lums.count / 2]), offset < -0.08 {
            return "OFF"
        }
    }

    // Dimmed and otherwise unclear pills: anything switch-sized that stands out from the row.
    func isFaint(_ x: Int, _ y: Int) -> Bool {
        let c = pixels.rgb(x, y)
        return max(abs(c.r - background.r), abs(c.g - background.g), abs(c.b - background.b))
            >= 0.04
    }

    func isSwitchSized(_ blob: Blob) -> Bool {
        let width = Double(blob.width)
        let height = Double(blob.height)
        return width >= 0.06 * W && width <= 0.24 * W
            && height >= 0.035 * W && height <= 0.12 * W
            && width / height >= 1.1 && width / height <= 3.2
            // Cards and banners run past the search region; switches do not.
            && blob.minX > xs.lowerBound && blob.maxX < xs.upperBound
            && Double(blob.inSpecBox) / specArea >= 0.08
    }

    /// A button-like capsule is one flat colour; a switch has a knob covering much of it.
    func isPlainCapsule(_ blob: Blob) -> Bool {
        var colors: [(r: Double, g: Double, b: Double)] = []
        for y in blob.minY...blob.maxY {
            for x in blob.minX...blob.maxX { colors.append(pixels.rgb(x, y)) }
        }
        let median = colors.sorted { luminance($0) < luminance($1) }[colors.count / 2]
        let flat = colors.filter {
            max(abs($0.r - median.r), abs($0.g - median.g), abs($0.b - median.b)) <= 0.02
        }
        return Double(flat.count) >= 0.78 * Double(colors.count)
    }

    let faint = blobs(xs: xs, ys: ys, specX: specX, specY: specY, matches: isFaint)
    return faint.contains { isSwitchSized($0) && !isPlainCapsule($0) } ? "UNKNOWN" : nil
}

// MARK: - Checkmark detection

/// True when a thin accent-blue mark (a picker's selection tick) sits at the row's right edge.
func detectCheckmark(_ pixels: Pixels, row: Box) -> Bool {
    // A picker row's label ends well before the right-edge checkmark column; long footer
    // paragraphs or right-aligned blue links ("About", "Charge to 100%") overlap it.
    if row.x + row.w >= 0.82 { return false }
    let W = Double(pixels.width)
    let H = Double(pixels.height)
    let centerY = row.y + row.h / 2
    let half = max(row.h * 0.65, 0.015)

    func clampX(_ v: Double) -> Int { max(0, min(pixels.width - 1, Int(v))) }
    func clampY(_ v: Double) -> Int { max(0, min(pixels.height - 1, Int(v))) }

    let x0 = clampX(0.84 * W)
    let x1 = clampX(0.96 * W)
    let y0 = clampY((centerY - half) * H)
    let y1 = clampY((centerY + half) * H)

    var colors: [(r: Double, g: Double, b: Double)] = []
    for y in y0...y1 {
        for x in x0...x1 { colors.append(pixels.rgb(x, y)) }
    }
    let background = colors.sorted { luminance($0) < luminance($1) }[colors.count / 2]

    var blueCount = 0
    var minBX = x1, maxBX = x0, minBY = y1, maxBY = y0
    for y in y0...y1 {
        for x in x0...x1 {
            let c = pixels.rgb(x, y)
            let p = hsv(c)
            if p.h >= 195 && p.h <= 235 && p.s >= 0.45 && p.v >= 0.45
                && max(abs(c.r - background.r), abs(c.g - background.g), abs(c.b - background.b))
                    >= 0.1
            {
                blueCount += 1
                if x < minBX { minBX = x }
                if x > maxBX { maxBX = x }
                if y < minBY { minBY = y }
                if y > maxBY { maxBY = y }
            }
        }
    }
    // A solid blue pill or button fills far more of the region than a stroke does, and a real
    // checkmark sits inside a compact, roughly square bounding box.
    let fraction = Double(blueCount) / Double(colors.count)
    guard blueCount >= 8 && fraction >= 0.012 && fraction <= 0.18 else { return false }
    let bw = Double(maxBX - minBX + 1)
    let bh = Double(maxBY - minBY + 1)
    return bw >= 0.02 * W && bw <= 0.085 * W
        && bh >= 0.02 * W && bh <= 0.085 * W
        && bw / bh >= 0.55 && bw / bh <= 1.8
}

// MARK: - OCR pipeline

let unavailableStates: Set<String> = [
    "connection paused", "iphone in use", "unlock iphone", "unable to connect",
    "connection interrupted", "iphone is locked", "reconnect", "waiting for iphone",
    "disconnected",
]
let unavailablePrefixes = ["iphone in use", "unable to connect"]

/// The mirroring error screens are sparse and put their state on a line of its own. Settings
/// text that merely mentions one of these words must not match.
func detectUnavailableReason(_ texts: [String]) -> String? {
    guard texts.count <= 6 else { return nil }
    return texts.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.first { text in
        let lower = text.lowercased()
        return unavailableStates.contains(lower)
            || unavailablePrefixes.contains { lower.hasPrefix($0) }
    }
}

func recognize(_ image: CGImage, fast: Bool) throws -> [(text: String, box: Box)] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = fast ? .fast : .accurate
    request.usesLanguageCorrection = true
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    let rows: [(text: String, box: Box)] = (request.results ?? []).compactMap { observation in
        guard let text = observation.topCandidates(1).first?.string else { return nil }
        let b = observation.boundingBox  // Vision: normalized, bottom-left origin.
        return (text, Box(x: b.minX, y: 1 - b.maxY, w: b.width, h: b.height))
    }
    return rows.sorted { ($0.box.y, $0.box.x) < ($1.box.y, $1.box.x) }
}

func jpegBase64(_ image: CGImage, width: Int, quality: Int) throws -> String {
    let height = max(1, Int((Double(image.height) * Double(width) / Double(image.width)).rounded()))
    guard
        let context = CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { throw HelperError("could not create JPEG context") }
    context.interpolationQuality = .high
    context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
    let data = NSMutableData()
    guard let scaled = context.makeImage(),
        let destination = CGImageDestinationCreateWithData(
            data, UTType.jpeg.identifier as CFString, 1, nil)
    else { throw HelperError("could not create JPEG encoder") }
    let options = [kCGImageDestinationLossyCompressionQuality: Double(quality) / 100]
    CGImageDestinationAddImage(destination, scaled, options as CFDictionary)
    guard CGImageDestinationFinalize(destination) else { throw HelperError("JPEG encoding failed") }
    return (data as Data).base64EncodedString()
}

struct CaptureOptions {
    var fast = false
    var includeImage = false
    var jpegWidth = 390
    var jpegQuality = 60
}

func analyze(_ image: CGImage, _ options: CaptureOptions) throws -> [String: Any] {
    let observations = try recognize(image, fast: options.fast)
    guard let pixels = Pixels(image) else { throw HelperError("could not read image pixels") }
    let reason = detectUnavailableReason(observations.map(\.text))
    let rows: [[String: Any]] = observations.map { row in
        let box = row.box
        let eligible = reason == nil && box.x < 0.65 && box.y > 0.04 && box.y < 0.96
        let toggle = eligible ? detectToggle(pixels, row: box) : nil
        return [
            "text": row.text,
            "box": [
                "x": decimal(box.x), "y": decimal(box.y),
                "w": decimal(box.w), "h": decimal(box.h),
            ],
            "toggle": toggle as Any? ?? NSNull(),
            "checkmark": eligible && toggle == nil && detectCheckmark(pixels, row: box),
        ]
    }
    var jpeg: Any = NSNull()
    if options.includeImage {
        jpeg = try jpegBase64(image, width: options.jpegWidth, quality: options.jpegQuality)
    }
    return [
        "ok": true,
        "width": image.width,
        "height": image.height,
        "unavailable_reason": reason as Any? ?? NSNull(),
        "image_hash": averageHash(image),
        "rows": rows,
        "jpeg_base64": jpeg,
        "duration_ms": decimal(elapsedMs(), places: 1),
    ]
}

func captureWindow() async throws -> CGImage {
    guard let window = findWindow() else { throw HelperError("iPhone Mirroring window not found") }
    let content = try await SCShareableContent.excludingDesktopWindows(
        false, onScreenWindowsOnly: false)
    guard let target = content.windows.first(where: { $0.windowID == window.id }) else {
        throw HelperError("iPhone Mirroring window is not shareable")
    }
    let filter = SCContentFilter(desktopIndependentWindow: target)
    let configuration = SCStreamConfiguration()
    let scale = Double(filter.pointPixelScale)
    configuration.width = Int(filter.contentRect.width * scale)
    configuration.height = Int(filter.contentRect.height * scale)
    configuration.showsCursor = false
    // Shadow padding would offset normalized coordinates from the window bounds.
    configuration.ignoreShadowsSingleWindow = true
    return try await SCScreenshotManager.captureImage(
        contentFilter: filter, configuration: configuration)
}

func loadImage(_ path: String) throws -> CGImage {
    let url = URL(fileURLWithPath: path) as CFURL
    guard let source = CGImageSourceCreateWithURL(url, nil),
        let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
    else { throw HelperError("could not load image") }
    return image
}

/// Runs both OCR levels on generated text so Vision compiles its models for this binary.
/// The first run of a new build can take tens of seconds; later runs reuse the cache.
func warmup() throws {
    guard
        let context = CGContext(
            data: nil, width: 640, height: 240, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { throw HelperError("could not create warmup context") }
    context.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    context.fill(CGRect(x: 0, y: 0, width: 640, height: 240))
    NSGraphicsContext.current = NSGraphicsContext(cgContext: context, flipped: false)
    ("Settings Battery" as NSString).draw(
        at: NSPoint(x: 40, y: 100),
        withAttributes: [.font: NSFont.systemFont(ofSize: 40), .foregroundColor: NSColor.black])
    guard let image = context.makeImage() else { throw HelperError("could not draw warmup image") }
    _ = try recognize(image, fast: false)
    _ = try recognize(image, fast: true)
}

// MARK: - CLI

let usage =
    "usage: mirror_helper status | capture [--fast] [--include-image] [--jpeg-width N] "
    + "[--jpeg-quality N] | detect-toggles <image> [--fast] | tap <x> <y> | "
    + "swipe <x1> <y1> <x2> <y2> [--duration-ms N] | key <home|spotlight|escape> | warmup"

func normalized(_ text: String) throws -> Double {
    guard let value = Double(text), value >= 0, value <= 1 else {
        throw HelperError("coordinate must be a number from 0 to 1: \(text)")
    }
    return value
}

func integer(_ args: [String], _ index: Int, _ range: ClosedRange<Int>) throws -> Int {
    guard index < args.count, let value = Int(args[index]), range.contains(value) else {
        throw HelperError("\(args[index - 1]) needs an integer in \(range)")
    }
    return value
}

func captureOptions(_ args: [String]) throws -> CaptureOptions {
    var options = CaptureOptions()
    var i = 0
    while i < args.count {
        switch args[i] {
        case "--fast": options.fast = true
        case "--include-image": options.includeImage = true
        case "--jpeg-width":
            i += 1
            options.jpegWidth = try integer(args, i, 16...4096)
        case "--jpeg-quality":
            i += 1
            options.jpegQuality = try integer(args, i, 1...100)
        default: throw HelperError("unknown option: \(args[i])")
        }
        i += 1
    }
    return options
}

func run(_ arguments: [String]) async throws -> [String: Any] {
    guard let command = arguments.first else { throw HelperError(usage) }
    let args = Array(arguments.dropFirst())
    switch command {
    case "warmup":
        try warmup()
        return ["ok": true, "duration_ms": decimal(elapsedMs(), places: 1)]
    case "status":
        let window = findWindow()
        var bounds: Any = NSNull()
        if let b = window?.bounds {
            bounds = ["x": b.minX, "y": b.minY, "width": b.width, "height": b.height]
        }
        return [
            "ok": true,
            "running": window != nil,
            "window_id": window.map { Int($0.id) } as Any? ?? NSNull(),
            "bounds": bounds,
            "frontmost": isFrontmost(),
        ]
    case "capture":
        let options = try captureOptions(args)
        return try analyze(try await captureWindow(), options)
    case "detect-toggles":
        guard let path = args.first else { throw HelperError(usage) }
        return try analyze(try loadImage(path), try captureOptions(Array(args.dropFirst())))
    case "tap":
        guard args.count == 2 else { throw HelperError(usage) }
        let point = try tap(try normalized(args[0]), try normalized(args[1]))
        return [
            "ok": true, "duration_ms": decimal(elapsedMs(), places: 1),
            "screen_x": point.x, "screen_y": point.y,
        ]
    case "swipe":
        guard args.count == 4 || (args.count == 6 && args[4] == "--duration-ms") else {
            throw HelperError(usage)
        }
        let duration = args.count == 6 ? try integer(args, 5, 30...5000) : 250
        try swipe(
            from: (try normalized(args[0]), try normalized(args[1])),
            to: (try normalized(args[2]), try normalized(args[3])),
            durationMs: Double(duration))
        return ["ok": true, "duration_ms": decimal(elapsedMs(), places: 1)]
    case "key":
        let keys: [String: (CGKeyCode, CGEventFlags)] = [
            "home": (18, .maskCommand), "spotlight": (20, .maskCommand), "escape": (53, []),
        ]
        guard args.count == 1, let (code, flags) = keys[args[0]] else {
            throw HelperError(usage)
        }
        _ = try prepareInput()
        try postKey(code, flags: flags)
        return ["ok": true, "duration_ms": decimal(elapsedMs(), places: 1), "key": args[0]]
    default:
        throw HelperError(usage)
    }
}

// Connects this process to the window server, which ScreenCaptureKit requires.
_ = NSApplication.shared

do {
    emit(try await run(Array(CommandLine.arguments.dropFirst())))
    exit(0)
} catch {
    let message = (error as? HelperError)?.description ?? error.localizedDescription
    emit(["ok": false, "error": message])
    exit(1)
}
