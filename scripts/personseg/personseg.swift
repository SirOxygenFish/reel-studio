// personseg <in_dir> <out_dir> : a person matte (grayscale PNG, same name) for every PNG in in_dir. Apple Vision, accurate quality,
// macOS 12+. Built by common.personseg() with swiftc on first use; used by visuals.py for "bgswap" (a photo behind the speaker).
import Foundation
import Vision
import CoreImage
import ImageIO
import UniformTypeIdentifiers
let a = CommandLine.arguments
guard a.count == 3 else { print("usage: personseg <in_dir> <out_dir>"); exit(2) }
let inD = URL(fileURLWithPath: a[1]), outD = URL(fileURLWithPath: a[2])
try? FileManager.default.createDirectory(at: outD, withIntermediateDirectories: true)
let files = try FileManager.default.contentsOfDirectory(atPath: inD.path).filter { $0.hasSuffix(".png") }.sorted()
let ctx = CIContext()
let req = VNGeneratePersonSegmentationRequest(); req.qualityLevel = .accurate; req.outputPixelFormat = kCVPixelFormatType_OneComponent8
var n = 0
for f in files {
  guard let src = CGImageSourceCreateWithURL(inD.appendingPathComponent(f) as CFURL, nil), let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { continue }
  let h = VNImageRequestHandler(cgImage: img, options: [:])
  do { try h.perform([req]) } catch { continue }
  guard let pb = req.results?.first?.pixelBuffer else { continue }
  var ci = CIImage(cvPixelBuffer: pb)
  let sx = CGFloat(img.width) / ci.extent.width, sy = CGFloat(img.height) / ci.extent.height
  ci = ci.transformed(by: CGAffineTransform(scaleX: sx, y: sy))
  guard let cg = ctx.createCGImage(ci, from: CGRect(x: 0, y: 0, width: img.width, height: img.height)) else { continue }
  let dst = CGImageDestinationCreateWithURL(outD.appendingPathComponent(f) as CFURL, UTType.png.identifier as CFString, 1, nil)!
  CGImageDestinationAddImage(dst, cg, nil); CGImageDestinationFinalize(dst); n += 1
}
print("personseg: \(n) mattes -> \(outD.path)")
